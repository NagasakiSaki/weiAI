"""Training quality monitoring, statistical testing, and anomaly detection (M7.4)."""
from __future__ import annotations

from math import comb, sqrt
from typing import Any


def wilson_interval(wins: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Return 95% Wilson score confidence interval in [0.0, 1.0]."""
    if n <= 0:
        return (0.0, 0.0)
    p = wins / n
    denom = 1.0 + z * z / n
    center = (p + z * z / (2.0 * n)) / denom
    half = z * sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return (round(max(0.0, center - half), 4), round(min(1.0, center + half), 4))


def mcnemar_exact(rescued: int, regressed: int) -> float:
    """Two-sided exact binomial McNemar p-value."""
    n = rescued + regressed
    if n <= 0:
        return 1.0
    k = min(rescued, regressed)
    tail = sum(comb(n, i) for i in range(k + 1)) / (2 ** n)
    return min(1.0, 2.0 * tail)


def death_stage_breakdown(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Compute stage-wise failure proportions across games."""
    n = len(rows)
    if n == 0:
        return {"early": 0.0, "mid": 0.0, "late": 0.0, "boss": 0.0}
    early = mid = late = boss = 0
    for r in rows:
        if r.get("win"):
            continue
        passed = int(r.get("passed") or 0)
        has_boss = bool(r.get("boss"))
        if has_boss or passed >= 13:
            boss += 1
        elif passed >= 10:
            late += 1
        elif passed >= 7:
            mid += 1
        else:
            early += 1
    return {
        "early": round(early / n, 4),
        "mid": round(mid / n, 4),
        "late": round(late / n, 4),
        "boss": round(boss / n, 4),
    }


def compute_behavior_divergence(
    incumbent_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
) -> float:
    """Estimate behavioral divergence rate between incumbent and candidate on paired seeds."""
    by_seed_inc = {r["seed"]: r for r in incumbent_rows}
    by_seed_cand = {r["seed"]: r for r in candidate_rows}
    common = sorted(set(by_seed_inc) & set(by_seed_cand))
    if not common:
        return 0.0
    changed = 0
    for s in common:
        a, b = by_seed_inc[s], by_seed_cand[s]
        if (
            a.get("win") != b.get("win")
            or a.get("passed") != b.get("passed")
            or round(float(a.get("fraction") or 0), 5) != round(float(b.get("fraction") or 0), 5)
            or a.get("layers") != b.get("layers")
            or a.get("level4") != b.get("level4")
            or a.get("level5") != b.get("level5")
            or a.get("route") != b.get("route")
            or (a.get("action_hash") and b.get("action_hash") and a.get("action_hash") != b.get("action_hash"))
        ):
            changed += 1
    return round(changed / len(common), 4)


STATUS_LABELS = {
    "effective_learning": "有效学习",
    "ineffective_repeat": "无效重复训练",
    "overfitting": "过拟合风险",
    "policy_degradation": "策略退化",
    "local_optimum": "疑似局部最优",
    "plateau": "训练平台期",
    "simulator_anomaly": "模拟器异常",
    "identical_policy": "候选与原策略完全一致",
    "exploring": "探索积累中",
}


def diagnose_training(
    *,
    promoted: bool,
    screened: bool,
    screen_gain: float,
    val_gain: float,
    behavior_change_rate: float,
    consecutive_no_improve: int,
    sim_errors: int,
    rescued: int,
    regressed: int,
    p_value: float,
) -> dict[str, Any]:
    """Classify current cycle training effectiveness and recommend adaptation."""
    alerts: list[str] = []
    if sim_errors > 0:
        status = "simulator_anomaly"
        alerts.append(f"检测到 {sim_errors} 次模拟器异常")
        action = "halt_or_verify_engine"
    elif behavior_change_rate <= 0.0 and rescued == 0 and regressed == 0:
        status = "identical_policy"
        alerts.append("候选策略与当前策略在验证集上行为完全一致，未产生新决策")
        action = "increase_exploration_and_diversify"
    elif val_gain < -0.02 and regressed > rescued and p_value <= 0.15:
        status = "policy_degradation"
        alerts.append("独立验证胜率显著下降，存在策略退化")
        action = "revert_and_adjust_focus"
    elif screened and screen_gain > 0.05 and val_gain <= 0.0 and consecutive_no_improve >= 1:
        status = "overfitting"
        alerts.append("复选集表现明显提升，但独立验证未同步提升，疑似过拟合筛选集")
        action = "expand_validation_and_regularize"
    elif promoted or (val_gain > 0.01 and rescued > regressed):
        status = "effective_learning"
        action = "continue_current_direction"
    elif consecutive_no_improve >= 3 and behavior_change_rate < 0.05:
        status = "local_optimum"
        alerts.append(f"连续 {consecutive_no_improve} 轮未提升且行为变化率仅 {behavior_change_rate:.1%}")
        action = "jump_out_local_optimum"
    elif consecutive_no_improve >= 2 and behavior_change_rate < 0.02:
        status = "ineffective_repeat"
        alerts.append("连续多轮产生几乎相同的候选策略")
        action = "switch_curriculum_and_boost_mutation"
    elif consecutive_no_improve >= 2:
        status = "plateau"
        alerts.append(f"连续 {consecutive_no_improve} 轮未达到晋级标准，进入平台期")
        action = "shift_weakness_focus"
    else:
        status = "exploring"
        action = "continue_current_direction"

    return {
        "status": status,
        "label": STATUS_LABELS[status],
        "alerts": alerts,
        "recommendedAction": action,
    }


def summarize_validation_rows(
    incumbent_rows: list[dict[str, Any]],
    candidate_rows: list[dict[str, Any]],
    *,
    cycle: int,
    cycle_seconds: float,
    promoted: bool,
    screened: bool,
    screen_gain: float,
    historical_best_rate: float,
    consecutive_no_improve: int,
    sim_errors: int = 0,
) -> dict[str, Any]:
    """Compute complete M7.4 evaluation record for one training cycle."""
    inc_by_seed = {r["seed"]: r for r in incumbent_rows}
    cand_by_seed = {r["seed"]: r for r in candidate_rows}
    common = sorted(set(inc_by_seed) & set(cand_by_seed))
    n = len(common)

    old_wins = sum(int(inc_by_seed[s].get("win") or 0) for s in common)
    new_wins = sum(int(cand_by_seed[s].get("win") or 0) for s in common)
    rescued = sum(1 for s in common if cand_by_seed[s].get("win") and not inc_by_seed[s].get("win"))
    regressed = sum(1 for s in common if inc_by_seed[s].get("win") and not cand_by_seed[s].get("win"))
    p_val = mcnemar_exact(rescued, regressed)

    cand_list = [cand_by_seed[s] for s in common]
    inc_list = [inc_by_seed[s] for s in common]

    old_rate = old_wins / max(1, n)
    new_rate = new_wins / max(1, n)
    current_best_rate = max(old_rate, new_rate) if promoted else old_rate
    hist_best = max(historical_best_rate, new_rate if promoted else old_rate)

    boss_games = [r for r in cand_list if r.get("boss")]
    boss_arrival = len(boss_games) / max(1, n)
    boss_avg_dmg = (
        sum(float(r.get("fraction") or 0.0) for r in boss_games) / len(boss_games)
        if boss_games
        else 0.0
    )
    avg_rounds = sum(int(r.get("passed") or 0) for r in cand_list) / max(1, n)

    inc_boss_games = [r for r in inc_list if r.get("boss")]
    inc_boss_arrival = len(inc_boss_games) / max(1, n)
    inc_avg_rounds = sum(int(r.get("passed") or 0) for r in inc_list) / max(1, n)

    div_rate = compute_behavior_divergence(inc_list, cand_list)
    val_gain = new_rate - old_rate
    minutes = max(cycle_seconds / 60.0, 1e-4)
    gain_per_min = round((val_gain * 100.0) / minutes, 4)

    next_no_improve = 0 if promoted else consecutive_no_improve + 1
    diag = diagnose_training(
        promoted=promoted,
        screened=screened,
        screen_gain=screen_gain,
        val_gain=val_gain,
        behavior_change_rate=div_rate,
        consecutive_no_improve=next_no_improve,
        sim_errors=sim_errors,
        rescued=rescued,
        regressed=regressed,
        p_value=p_val,
    )

    return {
        "cycle": cycle,
        "pairs": n,
        "old": old_wins,
        "new": new_wins,
        "oldRate": round(old_rate * 100.0, 2),
        "newRate": round(new_rate * 100.0, 2),
        "currentBestRate": round(current_best_rate * 100.0, 2),
        "historicalBestRate": round(hist_best * 100.0, 2),
        "roundGain": round(val_gain * 100.0, 2),
        "wilsonCI": [round(x * 100.0, 2) for x in wilson_interval(new_wins, n)],
        "incumbentCI": [round(x * 100.0, 2) for x in wilson_interval(old_wins, n)],
        "rescued": rescued,
        "regressed": regressed,
        "p": round(p_val, 6),
        "bossArrivalRate": round(boss_arrival * 100.0, 2),
        "incumbentBossArrivalRate": round(inc_boss_arrival * 100.0, 2),
        "bossAvgDamagePct": round(boss_avg_dmg * 100.0, 2),
        "avgRounds": round(avg_rounds, 2),
        "incumbentAvgRounds": round(inc_avg_rounds, 2),
        "stageDeathRates": death_stage_breakdown(cand_list),
        "behaviorChangeRate": round(div_rate * 100.0, 2),
        "gainPerComputeMin": gain_per_min,
        "cycleSeconds": round(cycle_seconds, 2),
        "consecutiveNoImprove": next_no_improve,
        "simErrors": sim_errors,
        "screened": screened,
        "promoted": promoted,
        "diagnosis": diag,
    }
