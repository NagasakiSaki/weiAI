"""Measure complete matches through the Python client on fixed seeds."""

from simulator.runtime import SOLO_MODE
import argparse
import json
import logging
import subprocess
import platform
from pathlib import Path
from random import Random
from time import perf_counter

from .client import Action, ProtocolSimulator
from .runtime import (CLIENT_VERSION, COMMIT, CORE_SHA256, DATA_SHA256, DEFAULT_BINARY, DEFAULT_DATA,
                      GAME_VERSION, OPTIONAL_TABLES, RELEASE, file_sha256)
from environments import CoopEnv, SoloEnv


def measure(
    sim: ProtocolSimulator, mode: str | int, seats: int, games: int, seed: int,
) -> dict[str, str | int | float]:
    start = perf_counter()
    steps = wins = rounds = 0
    for game_seed in range(seed, seed + games):
        rng = Random(game_seed)
        view = sim.reset(mode, game_seed, seats)
        for _ in range(10_000):
            if view.done:
                break
            groups: dict[str, list[Action]] = {}
            for action in view.legal:
                groups.setdefault(str(action[0]), []).append(action)
            if not groups:
                raise RuntimeError(f"no legal actions for mode {mode!r}, seed {game_seed}, step {steps}")
            group = groups[rng.choice(sorted(groups))]
            assert view.decision is not None
            view = sim.step(view.session, rng.choice(group), decision_id=view.decision.id)
            steps += 1
        if view.result is None:
            raise RuntimeError(f"mode {mode!r} seed {game_seed} exceeded the match step limit")
        outcome = view.result.get("victory")
        rounds_passed = view.result.get("roundsPassed")
        if type(outcome) is not bool or type(rounds_passed) is not int:
            raise RuntimeError(f"unexpected result for mode {mode!r}, seed {game_seed}")
        wins += outcome
        rounds += rounds_passed
        sim.close(view.session)
    elapsed = perf_counter() - start
    return {
        "mode": mode, "seats": seats, "games": games, "firstSeed": seed,
        "steps": steps, "wins": wins, "roundsPassed": rounds,
        "seconds": elapsed, "stepsPerSecond": steps / elapsed, "gamesPerSecond": games / elapsed,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, default=DEFAULT_BINARY)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    parser.add_argument("--games", type=int, default=20, help="matches per mode")
    parser.add_argument("--seed", type=int, default=1, help="first simulator and policy seed")
    args = parser.parse_args()
    if args.games < 1 or args.seed < 0 or args.seed + args.games > 2**32:
        parser.error("expected a positive game count and an unsigned 32-bit seed range")
    logging.basicConfig(level=logging.INFO)
    start = perf_counter()
    with ProtocolSimulator(args.binary, args.data) as sim:
        startup = perf_counter() - start
        rows = [measure(sim, SOLO_MODE, 1, args.games, args.seed),
                measure(sim, 2, 4, args.games, args.seed)]
        seat_rows = []
        for env, seats in ((SoloEnv(sim), 1), (CoopEnv(sim), 4)):
            steps = wins = 0
            begin = perf_counter()
            for seed in range(args.seed, args.seed + args.games):
                rng = Random(seed)
                env.reset(seed)
                for _ in range(10_000):
                    view = env.observe(env.current_player)
                    groups: dict[str, list[int]] = {}
                    for index, label in enumerate(view.actions):
                        groups.setdefault(json.loads(label)[0], []).append(index)
                    index = rng.choice(groups[rng.choice(sorted(groups))])
                    steps += 1
                    if env.step(view, index):
                        break
                else:
                    raise RuntimeError(f"seat environment exceeded step limit at seed {seed}")
                wins += int(env.observe(0).victory)
                env.drop()
            seconds = perf_counter() - begin
            seat_rows.append({"mode": SOLO_MODE if seats == 1 else "mode_multi_normal",
                              "seats": seats, "games": args.games, "firstSeed": args.seed,
                              "steps": steps, "wins": wins, "seconds": seconds,
                              "stepsPerSecond": steps / seconds, "gamesPerSecond": args.games / seconds})
    native = subprocess.check_output([str(args.binary.resolve()), "bench-match", "--data", str(args.data),
                                      "--runs", str(args.games), "--seed", str(args.seed),
                                      "--seats", "4", "--tier", "2"], encoding="utf-8")
    optional = {}
    for name in OPTIONAL_TABLES:
        path = args.data / "season" / f"{name}.json"
        optional[name] = file_sha256(path) if path.is_file() else None
    print(json.dumps({
        "gameVersion": GAME_VERSION, "supportedSimcoreRelease": RELEASE, "supportedSimcoreCommit": COMMIT,
        "binary": str(args.binary), "data": str(args.data), "startupSeconds": startup, "matches": rows,
        "seatEnvironments": seat_rows, "nativeCoop": json.loads(native),
        "clientVersion": CLIENT_VERSION, "binarySha256": file_sha256(args.binary),
        "releaseArchiveSha256": DATA_SHA256, "verifiedCoreSha256": CORE_SHA256,
        "optionalTableHashes": optional,
        "platform": platform.platform(), "python": platform.python_version(),
    }, indent=2))


if __name__ == "__main__":
    main()
