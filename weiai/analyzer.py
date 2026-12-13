"""Failure taxonomy, telemetry extraction, failure sample bank, and dynamic curriculum (M7.2)."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from math import log, sqrt
from random import Random
from typing import Any


FAILURE_TYPES: dict[str, str] = {
    "early_economy_collapse": "前期经济崩溃",
    "shop_level_timing_error": "升店时机错误",
    "refresh_buy_error": "刷新与购买决策错误",
    "merge_failure": "阵容合成失败",
    "bench_management_error": "备战席管理错误",
    "equipment_allocation_error": "装备分配错误",
    "transition_failure": "阵容转型失败",
    "midgame_hp_bleed": "中期掉血过多",
    "positioning_error": "地图站位错误",
    "boss_dps_insufficient": "Boss输出不足",
    "stage_or_boss_weakness": "特定敌人或地图适应性差",
}

HARD_STAGES = {"act3autochess_m03", "act3autochess_m04", "act3autochess_m06", "act3autochess_m12"}
HARD_BOSSES = {"boss_3", "boss_4", "boss_11", "boss_17", "boss_6"}


def extract_telemetry(arena, game: dict[str, Any]) -> dict[str, Any]:
    """Extract compact diagnostic telemetry from a completed Arena.play game."""
    rounds = game.get("rounds") or []
    stats = game.get("stats") or {}
    early_leaks = mid_leaks = late_leaks = 0
    worst_round = 1
    worst_leaks = 0
    first_leak_round = 0
    max_bench = 0
    sales = refreshes = wasted_gold = unequipped_end = 0
    max_members = 0
    r4_deployed = 0

    for w in rounds:
        rno = int(w.get("round") or 0)
        lk = int((w.get("stats") or {}).get("leaks") or 0)
        lp_drop = max(0, int(w.get("lp") or 0) - int(w.get("lpAfter") or 0))
        if lk > 0 and not first_leak_round:
            first_leak_round = rno
        if lk > worst_leaks or (lk == worst_leaks and lp_drop > 0):
            worst_leaks = lk
            worst_round = rno
        if rno <= 6:
            early_leaks += lk
        elif rno <= 10:
            mid_leaks += lk
        elif rno <= 13:
            late_leaks += lk
        if rno == 4:
            r4_deployed = sum(1 for p in (w.get("board") or {}).values() if p)
        bench_cnt = sum(1 for p in (w.get("bench") or []) if p)
        max_bench = max(max_bench, bench_cnt)
        wasted_gold += int(w.get("funds") or 0)
        op = w.get("operation") or {}
        max_members = max(max_members, int(op.get("members") or 0))
        for tr in w.get("trades") or []:
            cmd = tr.get("cmd")
            if cmd == "sell":
                sales += 1
            elif cmd == "refresh":
                refreshes += 1

    if rounds:
        last_w = rounds[-1]
        for zone in ("bench", "temp"):
            for p in last_w.get(zone) or []:
                if p and p.get("kind") == "item":
                    unequipped_end += 1

    # Check how many units on boss round actually cover boss target
    boss_cover_ratio = 1.0
    if rounds and rounds[-1].get("boss"):
        last_w = rounds[-1]
        target = set(map(tuple, (last_w.get("operation") or {}).get("target") or []))
        if target:
            from .roster import _coverage
            board_units = [p for p in (last_w.get("board") or {}).items() if p[1] and p[1]["id"] in arena.catalog.units]
            if board_units:
                covered = 0
                for pos_str, p in board_units:
                    r, c = map(int, pos_str.split(","))
                    u = arena.catalog.units[p["id"]]
                    if u.damage == "heal":
                        covered += 1
                        continue
                    cells = _coverage(u, r, c, p.get("dir") or "RIGHT")
                    if target & cells:
                        covered += 1
                boss_cover_ratio = round(covered / len(board_units), 3)

    return {
        "merges": int(stats.get("merges") or 0),
        "itemMerges": int(stats.get("itemMerges") or 0),
        "itemsEquipped": int(stats.get("itemsEquipped") or 0),
        "leaks": int(stats.get("leaks") or 0),
        "earlyLeaks": early_leaks,
        "midLeaks": mid_leaks,
        "lateLeaks": late_leaks,
        "worstRound": worst_round,
        "worstLeaks": worst_leaks,
        "firstLeakRound": first_leak_round,
        "r4Deployed": r4_deployed,
        "maxBench": max_bench,
        "sales": sales,
        "refreshes": refreshes,
        "wastedGold": wasted_gold,
        "unequippedEnd": unequipped_end,
        "maxMembers": max_members,
        "bossCoverRatio": boss_cover_ratio,
    }


def classify_failure(row: dict[str, Any]) -> dict[str, Any]:
    """Attribute primary and secondary failure causes from a game summary + telemetry."""
    if row.get("win"):
        return {
            "primary": None,
            "secondary": [],
            "targetRound": 14,
            "severity": 0.0,
            "summary": "主线通关",
        }

    passed = int(row.get("passed") or 0)
    boss = str(row.get("boss") or "")
    stage = str(row.get("stage") or "")
    fraction = float(row.get("fraction") or 0.0)
    layers = int(row.get("layers") or 0)
    lv4 = int(row.get("level4") or 0)
    lv5 = int(row.get("level5") or 0)
    route = str(row.get("route") or "")
    tel = row.get("telemetry") or {}

    scores: dict[str, float] = defaultdict(float)
    merges = int(tel.get("merges", 0))
    items_eq = int(tel.get("itemsEquipped", 0))
    early_leaks = int(tel.get("earlyLeaks", 0))
    mid_leaks = int(tel.get("midLeaks", 0))
    late_leaks = int(tel.get("lateLeaks", 0))
    worst_round = int(tel.get("worstRound", max(1, min(14, passed))))
    r4_dep = int(tel.get("r4Deployed", 6))
    max_bench = int(tel.get("maxBench", 0))
    sales = int(tel.get("sales", 0))
    refreshes = int(tel.get("refreshes", 0))
    wasted_gold = int(tel.get("wastedGold", 0))
    unequipped = int(tel.get("unequippedEnd", 0))
    max_members = int(tel.get("maxMembers", 0))
    boss_cover = float(tel.get("bossCoverRatio", 1.0))

    if passed <= 6 or (early_leaks >= 8 and passed <= 8) or (r4_dep and r4_dep <= 4 and early_leaks >= 4):
        scores["early_economy_collapse"] += 2.6 + 0.1 * early_leaks
    if wasted_gold >= 10 and passed <= 10:
        scores["early_economy_collapse"] += 1.2

    if (lv4 == 0 and passed >= 8) or (lv5 == 0 and passed >= 11 and layers >= 30):
        scores["shop_level_timing_error"] += 2.2
    elif lv4 and lv4 <= 6 and early_leaks >= 6:
        scores["shop_level_timing_error"] += 1.8

    if refreshes >= 10 and merges <= 2:
        scores["refresh_buy_error"] += 2.0
    elif passed >= 8 and layers < 25 and not boss:
        scores["refresh_buy_error"] += 1.6

    if passed >= 10 and merges <= 2:
        scores["merge_failure"] += 2.1
    elif passed >= 12 and merges <= 3:
        scores["merge_failure"] += 1.1

    if sales >= 5 or (max_bench >= 8 and (unequipped >= 1 or passed <= 11)):
        scores["bench_management_error"] += 1.9

    if unequipped >= 2 or (passed >= 9 and tel and items_eq <= 2):
        scores["equipment_allocation_error"] += 2.3

    if passed >= 9 and (route in ("奥术混编", "保血", "追核心") or (max_members and max_members < 6)) and layers < 75:
        scores["transition_failure"] += 2.4

    if not boss and 7 <= passed <= 12 and (mid_leaks >= 5 or late_leaks >= 5 or not tel):
        scores["midgame_hp_bleed"] += 2.5 + 0.08 * (mid_leaks + late_leaks)

    if boss and boss_cover < 0.72:
        scores["positioning_error"] += 2.6
    elif tel and int(tel.get("worstLeaks", 0)) >= 6:
        scores["positioning_error"] += 1.7

    if boss or passed >= 13:
        scores["boss_dps_insufficient"] += 2.8 + max(0.0, 1.0 - fraction) * 1.5

    if stage in HARD_STAGES or boss in HARD_BOSSES:
        scores["stage_or_boss_weakness"] += 1.5 if (boss or passed >= 10) else 1.0

    if not scores:
        scores["midgame_hp_bleed" if passed < 13 else "boss_dps_insufficient"] = 1.5

    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    primary = ranked[0][0]
    secondary = [k for k, _ in ranked[1:3]]
    if primary == "boss_dps_insufficient":
        target_round = 13
    elif primary == "early_economy_collapse":
        target_round = max(2, min(6, worst_round or 4))
    else:
        target_round = max(2, min(13, worst_round or max(2, passed - 1)))

    severity = round(min(1.0, (14 - min(14, passed)) / 10.0 * 0.6 + (1.0 - fraction) * 0.4), 3)
    return {
        "primary": primary,
        "primaryLabel": FAILURE_TYPES[primary],
        "secondary": secondary,
        "targetRound": target_round,
        "severity": severity,
        "summary": f"{FAILURE_TYPES[primary]}（第 {passed} 轮，{stage or '未知地图'}）",
    }


def summarize_failures(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize failure distribution across evaluated games."""
    losses = [r for r in rows if not r.get("win")]
    counts: Counter[str] = Counter()
    stages: Counter[str] = Counter()
    stage_totals: Counter[str] = Counter()
    bosses: Counter[str] = Counter()
    boss_totals: Counter[str] = Counter()
    target_rounds: dict[str, list[int]] = defaultdict(list)

    for r in rows:
        st = str(r.get("stage") or "")
        bs = str(r.get("boss") or "")
        if st:
            stage_totals[st] += 1
        if bs:
            boss_totals[bs] += 1
        if r.get("win"):
            continue
        diag = r.get("failure") or classify_failure(r)
        p = diag.get("primary")
        if p:
            counts[p] += 1
            target_rounds[p].append(int(diag.get("targetRound") or 7))
        for sec in diag.get("secondary") or ():
            counts[sec] += 0.35
        if st:
            stages[st] += 1
        if bs:
            bosses[bs] += 1

    total_losses = max(1, len(losses))
    breakdown = []
    for k, score in counts.most_common():
        rds = target_rounds.get(k, [])
        breakdown.append({
            "type": k,
            "label": FAILURE_TYPES.get(k, k),
            "count": round(score, 2),
            "share": round(min(1.0, score / total_losses) * 100.0, 1),
            "avgTargetRound": round(sum(rds) / len(rds), 1) if rds else 8.0,
        })

    weak_stages = sorted(
        (
            {
                "stage": s,
                "losses": stages[s],
                "total": stage_totals[s],
                "lossRate": round(stages[s] / max(1, stage_totals[s]) * 100.0, 1),
            }
            for s in stage_totals
        ),
        key=lambda x: (-x["lossRate"], -x["losses"]),
    )[:4]

    weak_bosses = sorted(
        (
            {
                "boss": b,
                "losses": bosses[b],
                "total": boss_totals[b],
                "lossRate": round(bosses[b] / max(1, boss_totals[b]) * 100.0, 1),
            }
            for b in boss_totals
        ),
        key=lambda x: (-x["lossRate"], -x["losses"]),
    )[:4]

    return {
        "totalGames": len(rows),
        "totalLosses": len(losses),
        "breakdown": breakdown,
        "weakStages": weak_stages,
        "weakBosses": weak_bosses,
    }


@dataclass
class CurriculumDecision:
    focus_types: list[str]
    focus_labels: list[str]
    weights: dict[str, float]
    target_rounds: dict[str, int]
    selected_seeds: list[int]
    exploration_seeds: int
    rationale: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def plan_dynamic_curriculum(
    *,
    failure_summary: dict[str, Any],
    bank_entries: list[dict[str, Any]],
    total_cases: int,
    rng: Random,
    used_seeds: set[int],
    bucket_stats: dict[str, dict[str, float]] | None = None,
    exploration_ratio: float = 0.25,
    seed_range: tuple[int, int] = (1501000000, 1531000000),
) -> CurriculumDecision:
    """Choose next-round training seeds and focus dynamically from failures, gain, and uncertainty."""
    bucket_stats = bucket_stats or {}
    breakdown = failure_summary.get("breakdown") or []
    total_attempts = sum(float(v.get("attempts", 0)) for v in bucket_stats.values()) + 1.0

    # Score each failure bucket: frequency * headroom * (gain_signal + ucb)
    priorities: dict[str, float] = {}
    avg_round_map: dict[str, int] = {}
    for item in breakdown:
        ftype = item["type"]
        freq = max(0.05, float(item["share"]) / 100.0)
        st = bucket_stats.get(ftype, {})
        attempts = float(st.get("attempts", 0))
        resolved = float(st.get("resolved", 0))
        avg_gain = float(st.get("avg_gain", 0.1))
        headroom = max(0.2, 1.0 - resolved / max(1.0, attempts + 2.0))
        ucb = sqrt(2.0 * log(total_attempts + 1.0) / (attempts + 1.0))
        priorities[ftype] = round(freq * headroom * (0.35 + max(0.0, avg_gain) + 0.45 * ucb), 4)
        avg_round_map[ftype] = max(2, min(13, int(round(item.get("avgTargetRound", 8)))))

    if not priorities:
        priorities = {
            "midgame_hp_bleed": 0.4,
            "boss_dps_insufficient": 0.4,
            "early_economy_collapse": 0.2,
        }
        avg_round_map = {"midgame_hp_bleed": 9, "boss_dps_insufficient": 13, "early_economy_collapse": 4}

    sorted_types = sorted(priorities.items(), key=lambda kv: -kv[1])
    focus_types = [k for k, _ in sorted_types[:3]]
    focus_labels = [FAILURE_TYPES.get(k, k) for k in focus_types]

    total_p = sum(priorities.values()) or 1.0
    weights = {k: round(v / total_p, 4) for k, v in priorities.items()}

    # Partition bank seeds by failure type
    by_type: dict[str, list[int]] = defaultdict(list)
    for entry in bank_entries:
        s = int(entry["seed"])
        if s not in used_seeds:
            by_type[entry["failure_type"]].append(s)
    for lst in by_type.values():
        rng.shuffle(lst)

    explore_n = max(1, int(round(total_cases * max(0.15, min(0.5, exploration_ratio)))))
    targeted_n = max(0, total_cases - explore_n)

    selected: list[int] = []
    seen = set(used_seeds)

    # First draw targeted seeds from failure bank proportionally to top priorities
    while len(selected) < targeted_n and any(by_type[t] for t in focus_types):
        for t in focus_types:
            if by_type[t] and len(selected) < targeted_n:
                s = by_type[t].pop()
                if s not in seen:
                    seen.add(s)
                    selected.append(s)

    # Fill remainder (targeted fallback + mandatory random exploration) with fresh seeds
    actual_explore = total_cases - len(selected)
    lo, hi = seed_range
    while len(selected) < total_cases:
        s = rng.randrange(lo, hi)
        if s not in seen:
            seen.add(s)
            selected.append(s)

    rationale = (
        f"聚焦薄弱项：{'、'.join(focus_labels)}；"
        f"定向样本 {total_cases - actual_explore} 局 + 随机探索 {actual_explore} 局"
    )
    return CurriculumDecision(
        focus_types=focus_types,
        focus_labels=focus_labels,
        weights=weights,
        target_rounds={k: avg_round_map.get(k, 8) for k in focus_types},
        selected_seeds=selected,
        exploration_seeds=actual_explore,
        rationale=rationale,
    )
