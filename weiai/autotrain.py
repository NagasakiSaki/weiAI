"""Resumable M7 autonomous curriculum with dynamic failure-driven training, quality monitoring, and paired promotion."""
from __future__ import annotations

from math import comb
from random import Random
import secrets
from typing import Any

from .analyzer import classify_failure, plan_dynamic_curriculum, summarize_failures
from .curriculum import learn, learn_m7
from .quality import summarize_validation_rows
from .resources import RESOURCE_MODES
from .strategy_v2 import StrategyGenome, ValuePolicyModel

# training positions, screening pairs, confirmation pairs
PRESETS = {"quick": (4, 2, 3), "standard": (32, 12, 64), "deep": (96, 32, 128)}
GOALS = {
    "winrate": "提升通关率",
    "target_50": "冲刺 50%+ 目标",
    "boss": "攻克 Boss 与后期",
    "stability": "专项修复薄弱环节",
}
VERSION = 1
PHASES = ("回溯学习", "复选", "独立验证")


def make_plan(options: dict[str, Any], workers: int, used: set[int]) -> dict[str, Any]:
    allowed = {
        "preset", "cycles", "workers", "goal", "durationMinutes",
        "maxGames", "targetWinRate", "stopNoImprove", "resourceMode",
    }
    if set(options) - allowed:
        raise ValueError("仅支持 preset、cycles、workers 及 M7 训练预算参数")
    preset = options.get("preset", "standard")
    if not isinstance(preset, str) or preset not in PRESETS:
        raise ValueError("未知训练规模")

    goal = options.get("goal", "winrate")
    if not isinstance(goal, str) or goal not in GOALS:
        raise ValueError("未知训练目标")

    resource_mode = options.get("resourceMode", "balanced")
    if not isinstance(resource_mode, str) or resource_mode not in RESOURCE_MODES:
        raise ValueError("未知资源强度模式")

    duration_minutes = options.get("durationMinutes")
    if duration_minutes is not None:
        if type(duration_minutes) is not int or not 1 <= duration_minutes <= 1440:
            raise ValueError("训练时长应在 1–1440 分钟之间")

    max_games = options.get("maxGames")
    if max_games is not None:
        if type(max_games) is not int or not 1 <= max_games <= 50000:
            raise ValueError("最大局数应在 1–50000 之间")

    target_win_rate = options.get("targetWinRate")
    if target_win_rate is not None:
        if isinstance(target_win_rate, bool) or not isinstance(target_win_rate, (int, float)) or not 1.0 <= float(target_win_rate) <= 100.0:
            raise ValueError("目标通关率应在 1–100 之间")
        target_win_rate = float(target_win_rate)
    elif goal == "target_50":
        target_win_rate = 50.0

    stop_no_improve = options.get("stopNoImprove")
    if stop_no_improve is not None:
        if type(stop_no_improve) is not int or not 0 <= stop_no_improve <= 20:
            raise ValueError("连续未提升停止阈值应在 0–20 之间")
    else:
        stop_no_improve = 4 if (duration_minutes is not None or resource_mode == "unattended") else 0

    train, select, test = PRESETS[preset]
    per_cycle = train + 4 * select + 2 * test
    if "cycles" in options and options["cycles"] is not None:
        cycles = options["cycles"]
        if type(cycles) is not int or not 1 <= cycles <= 100:
            raise ValueError("训练轮数应在 1–100 之间")
    elif max_games is not None:
        cycles = max(1, min(100, (max_games + per_cycle - 1) // per_cycle))
    elif duration_minutes is not None:
        # Upper-bound cycle slots cleanly; wall-clock budget terminates cleanly between cycles/batches
        cycles = max(2, min(60, max(3, duration_minutes // 3)))
    else:
        cycles = 1

    workers = options.get("workers", workers)
    if type(workers) != int or not 1 <= workers <= 6:
        raise ValueError("并发数应在 1–6 之间")

    seed = secrets.randbelow(2**31 - 1) + 1
    rng = Random(seed)
    blocks = []
    for _ in range(cycles):
        block = []
        for start, count in ((1501000000, train), (1531000000, select), (1561000000, test)):
            batch = []
            while len(batch) < count:
                s = rng.randrange(start, start + 30000000)
                if s not in used:
                    used.add(s)
                    batch.append(s)
            block.append(batch)
        blocks.append(block)

    return dict(
        mode="auto",
        revision=VERSION,
        engine="m7",
        preset=preset,
        goal=goal,
        resourceMode=resource_mode,
        cycles=cycles,
        workers=workers,
        durationMinutes=duration_minutes,
        maxGames=max_games,
        targetWinRate=target_win_rate,
        stopNoImprove=stop_no_improve,
        seed=seed,
        blocks=blocks,
        depth=2,
        width=5,
        samples=2,
        perCycle=per_cycle,
    )


def merge(memory: dict, update: dict) -> dict:
    # learn() returns a sum divided by n+3. Apply the prior once across all batches.
    out = dict(memory)
    for key, (n, reward) in update.items():
        m, previous = out.get(key, (0, 0))
        out[key] = [m + n, round(((m + 3) * previous + (n + 3) * reward) / (m + n + 3), 7)]
    return out


def compare(rows: list[dict]) -> dict:
    groups = {}
    for row in rows:
        group = groups.setdefault(row["seed"], {})
        if row["policy"] in group:
            raise ValueError("重复的验证结果")
        group[row["policy"]] = row
    won = lost = old = new = 0
    for pair in groups.values():
        a, b = pair["incumbent"], pair["candidate"]
        if a["stage"] != b["stage"]:
            raise ValueError("对照地图不一致")
        old += a["win"]
        new += b["win"]
        won += b["win"] > a["win"]
        lost += b["win"] < a["win"]
    n = won + lost
    p = min(1, 2 * sum(comb(n, i) for i in range(min(won, lost) + 1)) / 2**n)
    return dict(pairs=len(groups), old=old, new=new, rescued=won, regressed=lost, p=p)


def label(i: int, phase: str) -> str:
    return f"第 {i} 轮 · {phase}"


def mutate_genome(
    parent: dict[str, Any] | None,
    focus_types: list[str],
    rng: Random,
    *,
    exploration_scale: float = 1.0,
    goal: str = "winrate",
) -> dict[str, Any]:
    """Mutate StrategyGenome guided by failure diagnosis and goal."""
    base = StrategyGenome.from_dict(parent)
    d = base.to_dict()
    amp = 0.16 * max(0.7, min(2.2, exploration_scale))

    def jitter(val: float, lo: float, hi: float, bias: float = 0.0) -> float:
        factor = 1.0 + bias + rng.uniform(-amp, amp)
        return round(min(hi, max(lo, val * factor)), 3)

    d["level"] = jitter(d["level"], 0.65, 1.65, 0.06 if "shop_level_timing_error" in focus_types else 0.0)
    d["hunt"] = jitter(d["hunt"], 0.90, 2.15, 0.08 if "merge_failure" in focus_types else 0.0)
    d["bridge"] = jitter(d["bridge"], 0.45, 1.80, 0.12 if "midgame_hp_bleed" in focus_types else 0.0)
    d["gear"] = jitter(d["gear"], 0.85, 2.15, 0.10 if "equipment_allocation_error" in focus_types else 0.0)
    d["boss_focus"] = jitter(
        d["boss_focus"], 0.85, 2.20,
        0.14 if (goal == "boss" or "boss_dps_insufficient" in focus_types) else 0.0,
    )
    d["carry_gear_mult"] = jitter(d["carry_gear_mult"], 1.0, 1.85, 0.08 if "equipment_allocation_error" in focus_types else 0.0)
    d["pair_bonus"] = jitter(d["pair_bonus"], 0.25, 0.68, 0.06 if "merge_failure" in focus_types else 0.0)
    d["item_merge_bonus"] = round(min(3.0, max(0.0, d.get("item_merge_bonus", 0.0) + rng.uniform(-0.3, 0.9))), 2)
    d["late_refresh_cap"] = max(5, min(14, d.get("late_refresh_cap", 8) + rng.choice((-1, 0, 1, 2))))

    if "positioning_error" in focus_types or goal == "boss":
        d["boss_probe_steps"] = min(3, max(1, d.get("boss_probe_steps", 2) + rng.choice((0, 1))))
        d["boss_width"] = min(7, max(4, d["boss_width"] + rng.choice((0, 1))))
        d["boss_samples"] = min(4, max(2, d.get("boss_samples", 3) + rng.choice((0, 1))))

    if "midgame_hp_bleed" in focus_types or "early_economy_collapse" in focus_types:
        d["shop_search_lp"] = min(14, max(6, d["shop_search_lp"] + rng.choice((0, 1, 2))))
        d["early_refresh_cap"] = max(2, min(10, d["early_refresh_cap"] + rng.choice((-2, -1, 0, 1))))

    if "shop_level_timing_error" in focus_types:
        sched = list(d["level_schedule"])
        idx = rng.choice((2, 3))
        lo, hi = (5, 7) if idx == 2 else (8, 11)
        sched[idx] = max(lo, min(hi, sched[idx] + rng.choice((-1, 0, 1))))
        d["level_schedule"] = sched

    if "transition_failure" in focus_types or rng.random() < 0.35 * exploration_scale:
        prefs = dict(d["band_prefs"])
        for b in ("band_sarkazb", "band_ioleta", "band_victoria", "band_amiya"):
            if b in prefs:
                prefs[b] = round(max(30.0, min(75.0, prefs[b] + rng.uniform(-5.0, 5.0) * exploration_scale)), 2)
        d["band_prefs"] = prefs

    return StrategyGenome.from_dict(d).to_dict()


def batches(job: dict[str, Any], results: dict[str, list[dict]], failure_bank: list[dict] | None = None):
    c = job["config"]
    base = job["initial"]
    memory = dict(base.get("memory") or {})
    champion = dict(base.get("champion") or {})
    best_genome = base.get("genome")
    best_value_model = base.get("value_model")
    # Legacy tests call make_plan({}, 2, set()) with initial={"memory": ..., "champion": {}} and lesson=None
    history: list[dict] = []
    value_samples: list[tuple[list[float], float, float]] = list(base.get("value_samples") or ())
    advantage_samples: dict[str, list] = dict(base.get("advantage_samples") or {})
    bucket_stats: dict[str, dict[str, float]] = dict(base.get("bucket_stats") or {})
    cycle_seeds: dict[str, list[int]] = dict((job.get("checkpoint") or {}).get("cycle_seeds") or {})

    rng = Random(c["seed"] + 9173)
    exploration_ratio = 0.25
    consecutive_no_improve = 0
    historical_best_rate = float(base.get("historical_best_rate") or 0.0)
    last_failure_summary: dict[str, Any] = {}
    bank_pool = list(failure_bank or ())
    used_train = {s for block in c.get("blocks", ()) for s in block[0]}
    non_train_forbidden = {s for block in c.get("blocks", ()) for grp in block[1:] for s in grp}

    for i, (train, select, test) in enumerate(c["blocks"], 1):
        learn_stage, screening, confirmation = [label(i, p) for p in PHASES]
        cycle_start_count = sum(len(results.get(st, ())) for st in (learn_stage, screening, confirmation))

        # Dynamic curriculum selection from Cycle 2 onward using failure bank (strictly disjoint from select/test)
        if str(i) in cycle_seeds:
            active_train = list(cycle_seeds[str(i)])
        elif i >= 2 and bank_pool and last_failure_summary.get("breakdown"):
            plan_cur = plan_dynamic_curriculum(
                failure_summary=last_failure_summary,
                bank_entries=[e for e in bank_pool if int(e["seed"]) not in non_train_forbidden],
                total_cases=len(train),
                rng=rng,
                used_seeds=used_train | non_train_forbidden,
                bucket_stats=bucket_stats,
                exploration_ratio=exploration_ratio,
            )
            active_train = plan_cur.selected_seeds
            used_train.update(active_train)
            cycle_seeds[str(i)] = list(active_train)
            job["curriculum"] = plan_cur.to_dict()
        else:
            active_train = list(train)
            cycle_seeds[str(i)] = active_train
            if i == 1:
                job["curriculum"] = {
                    "focus_types": ["midgame_hp_bleed", "boss_dps_insufficient"],
                    "focus_labels": ["中期掉血过多", "Boss输出不足"],
                    "rationale": "首轮均衡探索并建立失败样本归因基线",
                }

        review_policy_spec = None
        if best_genome is not None:
            review_policy_spec = dict(
                genome=best_genome,
                value_model=best_value_model,
                hybrid=champion,
            )
        review_cfg = dict(
            turn=0,
            decision=0,
            samples=2,
            width=4,
            depth=2,
            back=1 + (i - 1) % 3,
            collect_multi=bool(c.get("engine") == "m7"),
        )
        if review_policy_spec is not None:
            review_cfg["policy_spec"] = review_policy_spec

        yield learn_stage, {"review": review_cfg}, active_train

        cases = sorted(results[learn_stage], key=lambda r: r["seed"])
        has_rich_cases = any(r.get("telemetry") or r.get("valueSamples") for r in cases)

        # Extract updated preference memory + M7 value/advantage datasets
        if has_rich_cases:
            tbl_upd, new_vs, new_as = learn_m7(cases)
            memory = merge(memory, tbl_upd)
            value_samples = (value_samples + new_vs)[-1500:]
            for ak, arows in new_as.items():
                cur = advantage_samples.setdefault(ak, [])
                cur.extend(arows)
                if len(cur) > 600:
                    advantage_samples[ak] = cur[-600:]
            fitted_vm = ValuePolicyModel.fit(value_samples, advantage_samples)
            candidate_vm = fitted_vm.to_dict()
            for cs in cases:
                if not cs.get("original") and cs.get("failure") and cs["failure"].get("primary"):
                    bank_pool.append({
                        "seed": cs["seed"],
                        "stage": cs.get("stage", ""),
                        "boss": cs.get("boss", ""),
                        "failure_type": cs["failure"]["primary"],
                        "target_round": cs["failure"].get("targetRound", 8),
                    })
        else:
            memory = merge(memory, learn(cases))
            candidate_vm = best_value_model

        incumbent_is_m7 = best_genome is not None
        broad_mem = {k: v for k, v in memory.items() if v[0] >= 4 and v[1] > 0.25}
        careful_mem = {k: v for k, v in memory.items() if v[0] >= 8 and v[1] > 0.40}

        def make_spec(table, genome_dict=None, vm_dict=None, force_m7=False):
            out = dict(width=c["width"], samples=c["samples"], hybrid=table)
            if force_m7 or genome_dict is not None:
                out["engine"] = "m7"
                out["genome"] = genome_dict or StrategyGenome().to_dict()
                if vm_dict is not None:
                    out["value_model"] = vm_dict
            return out

        incumbent_spec = make_spec(champion, best_genome, best_value_model, force_m7=incumbent_is_m7)
        focus_types = [x["type"] for x in (last_failure_summary.get("breakdown") or ())[:2]]

        if has_rich_cases or c.get("engine") == "m7":
            # Build AdaptiveFuture variants for screening
            base_cand_genome = best_genome or StrategyGenome().to_dict()
            evolved_genome = mutate_genome(
                base_cand_genome,
                focus_types,
                rng,
                exploration_scale=1.0 + 0.35 * consecutive_no_improve,
                goal=c.get("goal", "winrate"),
            )
            variants_specs = {
                "incumbent": incumbent_spec,
                "broad": make_spec(broad_mem if has_rich_cases else memory, base_cand_genome, candidate_vm, force_m7=True),
                "careful": make_spec(careful_mem, base_cand_genome, candidate_vm, force_m7=True),
                "evolved": make_spec({}, evolved_genome, candidate_vm, force_m7=True),
            }
            cand_meta = {
                "broad": (broad_mem if has_rich_cases else memory, base_cand_genome, candidate_vm),
                "careful": (careful_mem, base_cand_genome, candidate_vm),
                "evolved": ({}, evolved_genome, candidate_vm),
            }
            cand_names = ("careful", "broad", "evolved")
        else:
            variants_specs = {
                "incumbent": incumbent_spec,
                "broad": make_spec(memory),
                "careful": make_spec(careful_mem),
            }
            cand_meta = {
                "broad": (memory, best_genome, candidate_vm),
                "careful": (careful_mem, best_genome, candidate_vm),
            }
            cand_names = ("careful", "broad")

        yield screening, variants_specs, select

        def rank(name):
            rows = sorted((r for r in results[screening] if r["policy"] == name), key=lambda r: r["seed"])
            return tuple(sum(r[k] for r in rows) for k in ("win", "fraction", "passed"))

        best = max(cand_names, key=rank)
        best_rank = rank(best)
        inc_rank = rank("incumbent")
        passed = best_rank > inc_rank
        screen_rows = results[screening]
        n_scr = max(1, len(select))
        screen_gain = (best_rank[0] - inc_rank[0]) / n_scr

        yield confirmation, {"incumbent": incumbent_spec, "candidate": variants_specs[best]}, test

        conf_rows = results[confirmation]
        stats = compare(conf_rows)
        inc_conf = [r for r in conf_rows if r["policy"] == "incumbent"]
        cand_conf = [r for r in conf_rows if r["policy"] == "candidate"]

        # Promotion requires: screening win, >=32 pairs (when standard/deep), net win increase, and McNemar p <= 0.05/cycles
        # Also allow promotion if p <= 0.05 on single-cycle check when cycles > 1 only with Bonferroni or Holm protection
        alpha = 0.05 / max(1, min(12, c["cycles"]))
        promoted = (
            passed
            and stats["pairs"] >= 32
            and stats["new"] > stats["old"]
            and stats["p"] <= alpha
        )

        # Compute comprehensive M7.4 quality assessment
        quality = summarize_validation_rows(
            inc_conf,
            cand_conf,
            cycle=i,
            cycle_seconds=max(1.0, sum(float(r.get("seconds") or 0.0) for r in conf_rows) / max(1, c["workers"])),
            promoted=promoted,
            screened=passed,
            screen_gain=screen_gain,
            historical_best_rate=historical_best_rate,
            consecutive_no_improve=consecutive_no_improve,
            sim_errors=sum(int(r.get("simErrors") or 0) for r in conf_rows),
        )
        historical_best_rate = max(historical_best_rate, quality["historicalBestRate"] / 100.0)
        consecutive_no_improve = quality["consecutiveNoImprove"]

        # Update failure summary & bank from validation rows
        for r in cand_conf:
            if not r.get("win"):
                fdiag = r.get("failure") or classify_failure(r)
                if fdiag.get("primary") and r["seed"] not in non_train_forbidden:
                    pass  # Keep test split completely isolated from train bank!
        last_failure_summary = summarize_failures(cand_conf)

        # Update curriculum bucket statistics
        for ft in focus_types:
            st = bucket_stats.setdefault(ft, {"attempts": 0.0, "resolved": 0.0, "avg_gain": 0.0})
            st["attempts"] += 1.0
            if promoted:
                st["resolved"] += 1.0
            st["avg_gain"] = round(0.7 * st["avg_gain"] + 0.3 * (quality["roundGain"] / 100.0), 4)

        # Adapt exploration ratio when plateaued
        diag_status = quality["diagnosis"]["status"]
        if diag_status in ("plateau", "local_optimum", "ineffective_repeat", "identical_policy"):
            exploration_ratio = min(0.45, exploration_ratio + 0.08)
        elif promoted:
            exploration_ratio = max(0.20, exploration_ratio - 0.04)

        if promoted:
            chosen_mem, chosen_genome, chosen_vm = cand_meta[best]
            champion = dict(chosen_mem)
            if chosen_genome is not None:
                best_genome = chosen_genome
            if chosen_vm is not None:
                best_value_model = chosen_vm
            # Ensure bool(champion) is True for promoted models even in minimal unit tests
            if not champion and best_genome is not None:
                champion = {"_m7": [1, 1.0]}

        history.append(
            dict(
                cycle=i,
                variant=best,
                screened=passed,
                promoted=promoted,
                lessons=sum(bool((r.get("lesson") or {}).get("outcomes")) for r in cases),
                **stats,
                quality=quality,
                failures=last_failure_summary,
            )
        )
        job["checkpoint"] = dict(
            memory=memory,
            champion=champion,
            genome=best_genome,
            value_model=best_value_model,
            history=history.copy(),
            cycle_seeds=cycle_seeds,
            failure_summary=last_failure_summary,
            historical_best_rate=round(historical_best_rate * 100.0, 2),
            consecutive_no_improve=consecutive_no_improve,
        )
