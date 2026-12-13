"""Compare policies on identical game seeds through the seat-scoped environments."""
from collections.abc import Iterator, Sequence
from contextlib import suppress
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
import json
from random import Random
from statistics import fmean, pstdev

from agents import Agent, PolicySpec
from agents.catalog import SeasonCatalog
from environments import ACTION_CAPACITY, CoopEnv, SoloEnv
from research.diagnostics import SeatAudit, classify
from simulator import SimulatorError
from simulator.client import JSONObject


@dataclass(frozen=True)
class SeatMetrics:
    alive: bool
    life: float
    funds_left: float
    funds_gained: float
    funds_spent: float
    counted_leaks: int
    boss_damage: float
    band_id: str | None
    lineup: tuple[JSONObject, ...]


@dataclass(frozen=True)
class DecisionSample:
    state: JSONObject
    actions: tuple[str, ...]
    action_index: int
    legal_count: int
    reward: float = 0.0


@dataclass(frozen=True)
class SeatTrajectory:
    seat: int
    policy_seed: int
    decisions: tuple[DecisionSample, ...]
    terminated: bool
    truncated: bool


@dataclass(frozen=True)
class Episode:
    seed: int
    policy_seeds: tuple[int, ...]
    decisions_by_seat: tuple[int, ...]
    trace_sha256: str
    rounds_reached: int
    terminated: bool
    victory: bool | None
    reason: str
    rounds_passed: int | None
    main_boss_reached: bool | None
    hidden_boss_reached: bool | None
    hidden_boss_cleared: bool | None
    team_life: float | None
    seats: tuple[SeatMetrics, ...]
    trajectories: tuple[SeatTrajectory, ...] = ()
    diagnostics: JSONObject | None = None

    def metrics(self) -> dict:
        row = asdict(replace(self, trajectories=()))
        del row["trajectories"]
        return row


def run_episode(
    env: SoloEnv | CoopEnv, agents: Sequence[Agent], seed: int, *,
    max_steps: int = 2000, capture: bool = False, audit_catalog: SeasonCatalog | None = None,
) -> Episode:
    """Each seat receives a fresh seed, a detached view and the team's terminal reward."""
    seats = 4 if isinstance(env, CoopEnv) else 1
    if len(agents) != seats or len({id(agent) for agent in agents}) != seats:
        raise ValueError("expected a separate policy instance for every seat")
    if type(max_steps) is not int or max_steps < 1:
        raise ValueError("max_steps must be a positive integer")
    rng = Random(seed)
    policy_seeds = tuple(rng.getrandbits(32) for _ in agents)
    for agent, policy_seed in zip(agents, policy_seeds, strict=True):
        agent.reset(policy_seed)
    env.reset(seed)
    try:
        episode = _collect(env, agents, seed, policy_seeds, max_steps, capture, audit_catalog)
    except BaseException:
        with suppress(SimulatorError):
            env.drop()
        raise
    env.drop()
    return episode


def _collect(
    env: SoloEnv | CoopEnv, agents: Sequence[Agent], seed: int,
    policy_seeds: tuple[int, ...], max_steps: int, capture: bool, audit_catalog: SeasonCatalog | None,
) -> Episode:
    trace = sha256()
    decisions = [0] * len(agents)
    samples: list[list[DecisionSample]] = [[] for _ in agents]
    audits = [SeatAudit(audit_catalog) for _ in agents] if audit_catalog else None
    last_round = 0
    terminated = False
    for _ in range(max_steps):
        seat = env.current_player
        assert seat is not None
        view = env.observe(seat)
        count = len(view.actions)
        if not 0 < count <= ACTION_CAPACITY:
            raise ValueError(f"invalid legal menu size at seed {seed}, seat {seat}: {count}")
        action = agents[seat].act(replace(view, state=deepcopy(view.state)))
        if type(action) is not int or not 0 <= action < count:
            raise ValueError(f"policy returned an illegal index at seed {seed}, seat {seat}: {action!r}")
        trace.update(json.dumps([seat, view.state, view.actions, action], sort_keys=True,
                                separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n")
        last_round = view.state["round"]
        decisions[seat] += 1
        if capture:
            samples[seat].append(DecisionSample(view.state, view.actions, action, count))
        if audits is not None:
            audits[seat].observe(view.state, view.actions, action)
        terminated = env.step(view, action)
        if terminated:
            break

    result = env.terminal_metrics() if terminated else None
    victory = result["victory"] if result else None
    reason = result["reason"] if result else "step_limit"
    trajectories = []
    if capture:
        for seat, rows in enumerate(samples):
            if victory and rows:
                rows[-1] = replace(rows[-1], reward=1.0)
            trajectories.append(SeatTrajectory(seat, policy_seeds[seat], tuple(rows), terminated, not terminated))
    diagnostic = None
    if audits is not None:
        diagnostic = {
            **classify(reason, result["hiddenReached"] if result else None,
                       result["hiddenCleared"] if result else None, result["simErrors"] if result else None),
            "last_boss_pool": (result["lastBossPool"] or None) if result else None,
            "seats": [audit.result() for audit in audits],
        }
    return Episode(
        seed, policy_seeds, tuple(decisions), trace.hexdigest(),
        env.observe(0).state["round"] if terminated else last_round,
        terminated, victory, reason, result["roundsPassed"] if result else None,
        reason in ("victory", "defeat") if result else None,
        result["hiddenReached"] if result else None,
        result["hiddenCleared"] if result else None,
        result["teamLp"] if result else None,
        tuple(SeatMetrics(row["alive"], max(0.0, row["lp"]), row["funds"], row["fundsGained"],
                          row["gold"], int(row["leaks"]), row["bossDamage"], row["bandId"], tuple(row["lineup"]))
              for row in result["players"]) if result else (),
        tuple(trajectories), diagnostic,
    )


def evaluate(
    env: SoloEnv | CoopEnv, policies: Sequence[PolicySpec], seeds: Sequence[int],
    *, max_steps: int = 2000, capture: bool = False,
    catalog: SeasonCatalog | None = None, diagnostics: bool = False,
) -> Iterator[Episode]:
    """Yield one result per seed in order. Four specs can form a heterogeneous team."""
    if diagnostics and catalog is None:
        raise ValueError("strategy diagnostics need a static season catalog")
    agents = [spec.build(catalog=catalog, mode=str(env.configured_mode)) for spec in policies]
    for seed in seeds:
        yield run_episode(env, agents, seed, max_steps=max_steps, capture=capture,
                          audit_catalog=catalog if diagnostics else None)


def summarize(episodes: Sequence[Episode]) -> dict[str, int | float | None]:
    if not episodes:
        raise ValueError("expected at least one episode")
    finished = [row for row in episodes if row.terminated]
    wins = sum(row.victory is True for row in finished)
    boss = [row for row in finished if row.main_boss_reached]
    hidden = [row for row in finished if row.hidden_boss_reached]
    rounds = [row.rounds_passed for row in finished]
    seats = [seat for row in finished for seat in row.seats]
    funds_gained = sum(seat.funds_gained for seat in seats)
    return {
        "episodes": len(episodes),
        "completed": len(finished),
        "truncated": len(episodes) - len(finished),
        "wins": wins,
        "wins_per_seed": wins / len(episodes),
        "clear_rate": wins / len(finished) if finished else None,
        "main_boss_attempts": len(boss),
        "main_boss_win_rate": sum(row.victory for row in boss) / len(boss) if boss else None,
        "hidden_boss_attempts": len(hidden),
        "hidden_boss_win_rate": sum(row.hidden_boss_cleared for row in hidden) / len(hidden) if hidden else None,
        "mean_rounds_passed": fmean(rounds) if rounds else None,
        "rounds_passed_stddev": pstdev(rounds) if rounds else None,
        "mean_counted_leaks_per_seat": fmean(seat.counted_leaks for seat in seats) if seats else None,
        "mean_funds_left_per_seat": fmean(seat.funds_left for seat in seats) if seats else None,
        "funds_spent_to_gained": sum(seat.funds_spent for seat in seats) / funds_gained if funds_gained else None,
        "mean_decisions": fmean(sum(row.decisions_by_seat) for row in episodes),
    }
