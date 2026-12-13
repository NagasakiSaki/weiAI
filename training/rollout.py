"""Run paired-seed baselines on CPU and optionally export seat-scoped training data."""
from simulator.runtime import SOLO_MODE
import argparse
from contextlib import ExitStack
from dataclasses import asdict, replace
from datetime import datetime, timezone
import json
import logging
from pathlib import Path
import platform
import subprocess
from uuid import uuid4

from agents import POLICY_KINDS, PolicySpec
from agents.catalog import SeasonCatalog
from environments import ACTION_CAPACITY, CoopEnv, SoloEnv
from evaluation import evaluate, summarize
from experiments.provenance import runtime_identity, verify_source
from research.search import SearchSpace
from simulator import ProtocolSimulator, SimulatorError
from simulator.runtime import DEFAULT_BINARY, DEFAULT_DATA

log = logging.getLogger(__name__)


def _json(path: Path, value: dict) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as file:
        json.dump(value, file, indent=2, allow_nan=False)
        file.write("\n")


def _line(value: dict) -> str:
    return json.dumps(value, separators=(",", ":"), allow_nan=False) + "\n"


def _run(args: argparse.Namespace) -> None:
    source = verify_source(args.expect_commit, args.source_manifest)
    seeds = tuple(args.seeds)
    if len(seeds) != len(set(seeds)) or any(not 0 <= seed < 2**32 for seed in seeds):
        raise ValueError("seeds must be distinct unsigned 32-bit integers")
    if args.max_steps < 1:
        raise ValueError("max-steps must be positive")
    if args.policies is not None and len(args.policies) != len(set(args.policies)):
        raise ValueError("policy names must be distinct")
    modes = {"solo": args.solo_mode, "coop": args.coop_mode}
    if args.mode != "both":
        modes = {args.mode: modes[args.mode]}
    policies = [PolicySpec(kind, kind) for kind in (args.policies or ("random", "heuristic"))]
    if args.search_config:
        space = SearchSpace.from_json(json.loads(args.search_config.read_bytes()))
        policies.extend(space.candidates(limit=args.search_limit))
    elif args.search_limit is not None:
        raise ValueError("--search-limit requires --search-config")

    with ProtocolSimulator(args.binary, args.data) as sim:
        runtime = runtime_identity(sim)
        needs_catalog = args.diagnostics or any(spec.kind == "heuristic-v2" for spec in policies)
        catalog = SeasonCatalog.load(sim.data) if needs_catalog else None
        envs = {kind: (SoloEnv(sim, mode) if kind == "solo" else CoopEnv(sim, mode))
                for kind, mode in modes.items()}
        args.output.mkdir(parents=True, exist_ok=False)
        run_id = uuid4().hex
        _json(args.output / "manifest.json", {
            "schema_version": 1, "run_id": run_id, "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "source": source, "runtime": runtime, "modes": modes,
            "seeds": seeds, "policy_seed_rule": "random.Random(game_seed).getrandbits(32) per seat in order",
            "policies": [asdict(policy) for policy in policies], "max_steps": args.max_steps,
            "trajectories": args.trajectories, "diagnostics": args.diagnostics,
            "action_capacity": ACTION_CAPACITY,
            "python": platform.python_version(), "platform": platform.platform(),
        })
        reports = []
        with ExitStack() as stack:
            metrics = stack.enter_context((args.output / "episodes.jsonl").open("x", encoding="utf-8", newline="\n"))
            trajectories = stack.enter_context(
                (args.output / "trajectories.jsonl").open("x", encoding="utf-8", newline="\n")
            ) if args.trajectories else None
            for kind, env in envs.items():
                seats = 1 if kind == "solo" else 4
                for policy in policies:
                    series = []
                    for episode in evaluate(env, (policy,) * seats, seeds, max_steps=args.max_steps,
                                            capture=trajectories is not None, catalog=catalog,
                                            diagnostics=args.diagnostics):
                        baseline = {"run_id": run_id, "mode": kind, "policy": policy.name}
                        metrics.write(_line({**baseline, **episode.metrics()}))
                        if trajectories is not None:
                            for row in episode.trajectories:
                                trajectories.write(_line({**baseline, "seed": episode.seed, **asdict(row)}))
                        # Keep the summary small when exporting long trajectories.
                        series.append(replace(episode, trajectories=()))
                    score = {"mode": kind, "policy": policy.name, **summarize(series)}
                    reports.append(score)
                    log.info("%s/%s: %d completed, %d truncated, %d wins", kind, policy.name,
                             score["completed"], score["truncated"], score["wins"])
        _json(args.output / "summary.json", {"schema_version": 1, "run_id": run_id, "results": reports})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, fromfile_prefix_chars="@")
    parser.add_argument("--output", required=True, type=Path, help="new experiment directory")
    parser.add_argument("--mode", choices=("both", "solo", "coop"), default="both")
    parser.add_argument("--solo-mode", default=SOLO_MODE)
    parser.add_argument("--coop-mode", default="mode_multi_normal")
    parser.add_argument("--policy", choices=POLICY_KINDS, action="append", dest="policies")
    parser.add_argument("--seeds", nargs="+", type=int, required=True)
    parser.add_argument("--max-steps", type=int, default=2000)
    parser.add_argument("--trajectories", action="store_true")
    parser.add_argument("--diagnostics", action="store_true", help="add decision and terminal audit to episode records")
    parser.add_argument("--search-config", type=Path)
    parser.add_argument("--search-limit", type=int)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--source-manifest", type=Path)
    parser.add_argument("--expect-commit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        _run(args)
    except (OSError, TypeError, ValueError, subprocess.CalledProcessError, SimulatorError) as error:
        parser.exit(1, f"Rollout failed: {error}\n")


if __name__ == "__main__":
    main()
