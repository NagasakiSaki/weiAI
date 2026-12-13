"""M7.3 Adaptive Strategy Engine: capital-anchored genome, multi-step verified Boss probes, and learned value/policy models."""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
from typing import Any

import numpy as np

from simulator.client import EngineRejected
from .future import Future, adjust, options as tactical_options, shop_options, worlds
from .horizon import CARRY, JESS, VICTORIA, forecast
from .roster import decode, _coverage


CARRIES = ("维娜·维多利亚", "涤火杰西卡", "水灯心", "烛煌", "酒神", "逻各斯", "圣聆初雪", "凛御银灰")
DEFAULT_BAND_PREFS: dict[str, float] = {
    "band_harold": 100.0,
    "band_weakness": 80.0,
    "band_sarkazb": 60.0,
    "band_ioleta": 55.0,
    "band_victoria": 52.0,
    "band_amiya": 48.0,
    "band_smith": 45.0,
    "band_mlynar": 44.0,
    "band_takecare": 42.0,
    "band_jesica": 40.0,
}


@dataclass(frozen=True)
class StrategyGenome:
    """Evolvable parameter genome anchored on proven M6/M6.5 capital baseline."""
    level: float = 0.85
    hunt: float = 1.25
    bridge: float = 1.0
    gear: float = 1.3
    boss_focus: float = 1.0
    carry_gear_mult: float = 1.0
    pair_bonus: float = 0.40
    cash: int = 5
    depth: int = 4
    early_refresh_cap: int = 8
    late_refresh_cap: int = 8
    shape_moves: int = 0
    level_schedule: tuple[int, int, int, int, int] = (3, 5, 6, 10, 12)
    samples: int = 2
    boss_samples: int = 3
    width: int = 5
    boss_width: int = 6
    boss_probe_steps: int = 2
    shop_search_lp: int = 7
    shop_search_r13_lp: int = 12
    tactical_rounds: tuple[int, ...] = (7, 8, 9, 11, 12, 13, 14)
    item_merge_bonus: float = 0.0
    band_prefs: tuple[tuple[str, float], ...] = tuple(DEFAULT_BAND_PREFS.items())

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["level_schedule"] = list(self.level_schedule)
        d["tactical_rounds"] = list(self.tactical_rounds)
        d["band_prefs"] = dict(self.band_prefs)
        return d

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "StrategyGenome":
        if not raw:
            return cls()
        kw = dict(raw)
        if "level_schedule" in kw and isinstance(kw["level_schedule"], list):
            kw["level_schedule"] = tuple(int(x) for x in kw["level_schedule"])
        if "tactical_rounds" in kw and isinstance(kw["tactical_rounds"], list):
            kw["tactical_rounds"] = tuple(int(x) for x in kw["tactical_rounds"])
        if "band_prefs" in kw and isinstance(kw["band_prefs"], dict):
            kw["band_prefs"] = tuple((str(k), float(v)) for k, v in kw["band_prefs"].items())
        valid = {f for f in cls.__dataclass_fields__}
        return cls(**{k: v for k, v in kw.items() if k in valid})


FEATURE_DIM = 18
ACTION_KINDS = ("主力", "混编", "装备", "levelUp", "refresh", "保持阵容")


def extract_public_features(agent: Any, view: Any) -> np.ndarray:
    """Extract 18 strictly public-information normalized features from PlayerView."""
    s = view.state
    turn = float(s.get("round") or 1)
    lp = float(s.get("lp") or 0)
    shop = s.get("shop") or {}
    lv = float(shop.get("level") or 1)
    funds = float(s.get("funds") or 0)
    board_pieces = [p for p in (s.get("board") or {}).values() if p and p.get("id") in agent.units]
    hand_pieces = [p for p in (s.get("hand") or []) if p and p.get("id") in agent.units]

    names = [agent.names.get(p["id"], "") for p in board_pieces]
    distinct_vic = len({agent.names[p["id"]] for p in board_pieces if VICTORIA in agent.bonds.get(p["id"], ())})
    layers = float((getattr(agent, "layers", {}) or {}).get(VICTORIA, 0))
    golden_cnt = sum(1 for p in board_pieces if agent.units[p["id"]].golden)
    carry_cnt = sum(1 for n in names if n in CARRIES)
    has_jess = float(JESS in names)
    has_carry = float(CARRY in names)
    has_vina = float("维娜·维多利亚" in names)
    total_items = sum(sum(1 for it in p.get("items", ()) if it) for p in board_pieces)
    has_healer = float(any(agent.units[p["id"]].damage == "heal" for p in board_pieces))

    all_counts = Counter(p["id"] for p in board_pieces + hand_pieces)
    bench_pairs = sum(1 for cid, cnt in all_counts.items() if cnt >= 2 and not agent.units[cid].golden)
    missing_core = sum(1 for n in (JESS, CARRY, "哈洛德") if n not in names)

    boss_cov = 0.0
    if turn >= 14 and getattr(agent, "target", None) and board_pieces:
        covered = 0
        for pos, p in (s.get("board") or {}).items():
            if not p or p["id"] not in agent.units:
                continue
            r, c = map(int, pos.split(","))
            if set(agent.target) & _coverage(agent.units[p["id"]], r, c, p.get("dir") or "RIGHT"):
                covered += 1
        boss_cov = covered / len(board_pieces)

    return np.array([
        1.0,
        turn / 14.0,
        min(lp, 40.0) / 30.0,
        lv / 6.0,
        min(funds, 20.0) / 15.0,
        len(board_pieces) / 8.0,
        distinct_vic / 6.0,
        min(layers, 300.0) / 250.0,
        min(golden_cnt, 6.0) / 6.0,
        min(carry_cnt, 5.0) / 5.0,
        has_jess,
        has_carry,
        has_vina,
        min(total_items, 16.0) / 12.0,
        has_healer,
        float(lp <= 10 or len(board_pieces) < min(turn + 1, 6)),
        min(bench_pairs, 4.0) / 4.0,
        boss_cov if turn >= 14 else (3.0 - missing_core) / 3.0,
    ], dtype=np.float64)


class ValuePolicyModel:
    """Ridge-regularized linear value V(s) and action advantage A(s, kind) model."""

    def __init__(
        self,
        value_weights: list[float] | None = None,
        action_weights: dict[str, list[float]] | None = None,
        samples_seen: int = 0,
    ) -> None:
        self.value_weights = np.array(value_weights if value_weights else [0.0] * FEATURE_DIM, dtype=np.float64)
        self.action_weights: dict[str, np.ndarray] = {
            k: np.array((action_weights or {}).get(k, [0.0] * FEATURE_DIM), dtype=np.float64)
            for k in ACTION_KINDS
        }
        self.samples_seen = int(samples_seen)

    def predict_value(self, features: np.ndarray) -> float:
        if not np.any(self.value_weights):
            return 0.0
        return max(-1.0, min(1.0, float(np.dot(self.value_weights, features))))

    def predict_action_bonus(self, features: np.ndarray, kind: str) -> float:
        w = self.action_weights.get(kind)
        if w is None or not np.any(w):
            return 0.0
        return max(-2.5, min(2.5, float(np.dot(w, features))))

    def to_dict(self) -> dict[str, Any]:
        return {
            "valueWeights": [round(float(x), 6) for x in self.value_weights],
            "actionWeights": {k: [round(float(x), 6) for x in v] for k, v in self.action_weights.items()},
            "samplesSeen": self.samples_seen,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "ValuePolicyModel":
        if not raw:
            return cls()
        return cls(
            value_weights=raw.get("valueWeights"),
            action_weights=raw.get("actionWeights"),
            samples_seen=int(raw.get("samplesSeen") or 0),
        )

    @classmethod
    def fit(
        cls,
        value_samples: list[tuple[list[float], float, float]],
        advantage_samples: dict[str, list[tuple[list[float], float, float]]],
        alpha: float = 60.0,
    ) -> "ValuePolicyModel":
        """Fit V(s) and A(s, k) with strong ridge regularization to avoid small-sample noise."""
        vw = np.zeros(FEATURE_DIM, dtype=np.float64)
        if len(value_samples) >= 24:
            X = np.array([row[0] for row in value_samples], dtype=np.float64)
            y = np.array([row[1] for row in value_samples], dtype=np.float64)
            w = np.array([max(0.1, row[2]) for row in value_samples], dtype=np.float64)
            WX = X * w[:, None]
            A = X.T @ WX + alpha * np.eye(FEATURE_DIM)
            vw = np.linalg.solve(A, WX.T @ y)

        aw: dict[str, list[float]] = {}
        total_n = len(value_samples)
        for kind in ACTION_KINDS:
            rows = advantage_samples.get(kind) or []
            total_n += len(rows)
            if len(rows) < 16:
                aw[kind] = [0.0] * FEATURE_DIM
                continue
            X = np.array([row[0] for row in rows], dtype=np.float64)
            y = np.array([row[1] for row in rows], dtype=np.float64)
            w = np.array([max(0.1, row[2]) for row in rows], dtype=np.float64)
            WX = X * w[:, None]
            A = X.T @ WX + (alpha * 1.5) * np.eye(FEATURE_DIM)
            sol = np.linalg.solve(A, WX.T @ y)
            aw[kind] = [float(x) for x in sol]

        return cls(value_weights=[float(x) for x in vw], action_weights=aw, samples_seen=total_n)


def public_board_signature(view: Any, round_no: int) -> str:
    """Deterministic key over strictly public state for local probe caching."""
    s = view.state
    payload = (
        round_no,
        s.get("lp"),
        s.get("funds"),
        s.get("bandId"),
        sorted((k, v["id"], v.get("dir"), tuple(it["id"] for it in v.get("items", ()) if it))
               for k, v in (s.get("board") or {}).items() if v),
    )
    return hashlib.sha1(repr(payload).encode("utf-8")).hexdigest()[:16]


class AdaptiveFuture(Future):
    """M7.3 adaptive decision engine preserving M6.5 capital baseline + fallback bands + 2-step Boss probes."""

    def __init__(
        self,
        catalog,
        tables,
        stage,
        genome: StrategyGenome | dict | None = None,
        value_model: ValuePolicyModel | dict | None = None,
        preference=None,
    ) -> None:
        g = genome if isinstance(genome, StrategyGenome) else StrategyGenome.from_dict(genome)
        super().__init__(catalog, tables, stage, base="capital", count=g.samples, width=g.width)
        self.genome = g
        self.value_model = (
            value_model if isinstance(value_model, ValuePolicyModel) else ValuePolicyModel.from_dict(value_model)
        )
        self.band_prefs = dict(g.band_prefs)
        self.schedule = g.level_schedule
        from .horizon import Style
        self.style = Style(
            level=g.level,
            hunt=g.hunt,
            bridge=g.bridge,
            cash=g.cash,
            gear=g.gear,
            depth=g.depth,
            equip=True,
            shape=g.shape_moves > 0,
            focus=True,
            invest=True,
        )
        self.probe_cache: dict[str, Any] = {}
        self.boss_probe_count = 0
        if preference is not None:
            self.preference = preference

    def rating(self, key) -> float:
        score = super().rating(key)
        if self.genome.boss_focus != 1.0 and self.round >= 11 and self.names[key] in CARRIES:
            score += (self.genome.boss_focus - 1.0) * 2.5
        return score

    def allocate(self, matrix, slots, field) -> None:
        super().allocate(matrix, slots, field)
        if self.genome.carry_gear_mult != 1.0:
            for j, loc in enumerate(slots):
                ident = field[loc]["id"]
                if self.names[ident] in CARRIES:
                    for row in matrix:
                        if row[j] > 0:
                            row[j] *= self.genome.carry_gear_mult

    def manage(self, s, field, bench, offers, basic, counts, strength, sale, merge):
        if (
            self.genome.pair_bonus == 0.40
            and self.genome.early_refresh_cap == 8
            and self.genome.late_refresh_cap == 8
            and self.genome.item_merge_bonus == 0.0
        ):
            return super().manage(s, field, bench, offers, basic, counts, strength, sale, merge)

        if merge is not None:
            return merge
        if self.style.invest:
            for k, entries in offers.items():
                if k not in self.items:
                    continue
                name = self.items[k]["name"]
                if (
                    name in ("简易通讯机", "拟态物质", "博士投影", "人事部文档", "寻呼模块", "人事部记录")
                    or (name == "精打细算玩偶" and self.round <= 9)
                    or (name == "见钱眼开玩偶" and self.round < 14)
                ):
                    return entries[0][0]
        missing = tuple(n for n in (JESS, CARRY, "哈洛德") if not self.owned[n])
        if self.style.focus and self.round >= 6:
            priority = [
                (self.rating(k), entry[0][0])
                for k, entry in offers.items()
                if k in self.units and self.names[k] in missing
            ]
            if priority:
                return max(priority)[1]
        shop, funds = s["shop"], s["funds"]
        lv = shop["level"]
        danger = s["lp"] <= 11 or len(field) < min(self.round + 1, 6)
        token = (lv, shop["upgradePrice"], funds, missing, danger)
        if token not in self.cache:
            self.cache[token] = forecast(
                self.round, lv, shop["upgradePrice"], funds,
                self.economy["income"], self.rules["upgradePrices"],
                self.odds(missing), len(missing), danger, self.style,
            )
        estimates = self.cache[token]
        action = max(estimates, key=estimates.get)
        if "levelUp" in basic or not self.plan:
            self.plan = {k: round(v, 2) for k, v in estimates.items()}

        liquidation = sale[1] is not None and sale[0] > -11 and self.sales < self.style.cash
        for slot in shop["slots"]:
            if not slot or slot.get("sold") or slot.get("id") not in self.units:
                continue
            k = slot["id"]
            name = self.names[k]
            important = name in missing or (counts[k] >= 2 and VICTORIA in self.bonds[k])
            if important and k not in offers and funds < self.units[k].price and self.round >= 4:
                if liquidation and len(bench) >= self.units[k].price - funds:
                    self.sales += 1
                    return sale[1]
                if not shop["frozen"] and "freeze" in basic and self.round < 14:
                    return basic["freeze"]
        if s["hand"].count(None) <= 1 and liquidation:
            self.sales += 1
            return sale[1]

        bare = sum(not any(p["items"]) and VICTORIA in self.bonds[p["id"]] for p in field.values())
        best = (0.0, None)
        for k, entries in offers.items():
            cost = entries[0][1]
            if k in self.units:
                worth = self.rating(k)
                if len(field) >= self.catalog.deploy_cap:
                    worth = max(worth - strength[l] + self.delta(k, p["id"]) for l, p in field.items())
                if counts[k] and self.round < 14:
                    worth = max(worth, (self.genome.pair_bonus if VICTORIA in self.bonds[k] else 0.13) * self.rating(k))
                if self.names[k] in missing:
                    worth += 6.0
                if VICTORIA in self.bonds[k] and not self.owned[self.names[k]] and self.members < 6:
                    worth += 2.0
            else:
                worth = max((self.gear_gain(k, self.units[p["id"]]) for p in field.values() if len(p["items"]) < 2), default=0.0)
                if counts[k] == 1 and worth > 0.4:
                    worth += self.genome.item_merge_bonus
                if bare and worth and self.round >= 4:
                    worth += self.style.gear * (min(4.0, bare * 1.2) + 2.0 * ("重锤" in self.items[k]["name"]))
            score = worth - 0.35 * cost
            if score > best[0]:
                best = (score, entries[0][0])

        if "levelUp" in basic and lv < 6 and self.round >= self.schedule[lv - 1] and len(field) >= 4:
            if action == "levelUp" and (best[0] < 6 or self.round > self.schedule[lv - 1] and best[0] < 10):
                return basic["levelUp"]
        if best[0] > (0.9 if action == "refresh" else 0.2):
            return best[1]
        rcap = self.genome.early_refresh_cap if lv <= 3 else self.genome.late_refresh_cap
        if not shop["frozen"] and "refresh" in basic and self.refreshes < rcap:
            if shop["freeRefreshes"] or funds >= (4 if lv >= 4 else 3):
                self.refreshes += 1
                return basic["refresh"]
            if liquidation and lv >= 4 and missing and len(bench) >= 4 - funds:
                self.sales += 1
                return sale[1]
        return None

    def decide(self, trials, view):
        s = view.state
        turn = s["round"]
        self.seen.update(slot["id"] for slot in s["shop"]["slots"] if slot and slot.get("id") in self.units)
        if self.turn != turn:
            self.boss_probe_count = 0

        if self.finish:
            self.finish = False
            return view.actions.index('["end"]')

        if view.actions and view.actions[0].startswith('["pickBand"') and self.band_prefs:
            best_idx = 0
            best_sc = -1e9
            for idx, lbl in enumerate(view.actions):
                cmd, *args = decode(lbl)
                if cmd == "pickBand":
                    bid = args[0]
                    sc = self.band_prefs.get(bid, 0.0) + self.catalog.starting_life.get(bid, 22) * 0.5
                    if sc > best_sc:
                        best_sc = sc
                        best_idx = idx
            return best_idx

        choice = super(Future, self).act(view)

        if self.macro:
            choice = self.macro(self, trials, view, choice)
        elif (
            turn in (11, 12, 13)
            and turn not in self.checked
            and s["lp"] <= (self.genome.shop_search_r13_lp if turn == 13 else self.genome.shop_search_lp)
            and view.actions[choice] in ('["levelUp"]', '["refresh"]')
            and s["funds"] >= 4
        ):
            self.checked.add(turn)
            choice = trials.compare(self, view, choice, self.count, 2, min(14, turn + 1))

        if self.preference and turn not in self.checked:
            choice = self.preference(self, trials, view, choice)

        if self.value_model.samples_seen >= 8000 and turn >= 5 and turn not in self.checked:
            cmd0 = decode(view.actions[choice])[0]
            if cmd0 in ("buy", "refresh", "levelUp"):
                opts = shop_options(self, view, choice, 4)
                if len(opts) >= 2:
                    feats = extract_public_features(self, view)
                    from .curriculum import category
                    orig_b = self.value_model.predict_action_bonus(feats, category(self, view, choice))
                    best_opt = max(
                        opts,
                        key=lambda idx: self.value_model.predict_action_bonus(feats, category(self, view, idx)),
                    )
                    if best_opt != choice and (self.value_model.predict_action_bonus(feats, category(self, view, best_opt)) - orig_b) > 1.0:
                        self.checked.add(turn)
                        adjust(self, view.actions[choice], view.actions[best_opt])
                        return best_opt

        if view.actions[choice] != '["end"]' or turn not in self.genome.tactical_rounds:
            return choice

        sig = public_board_signature(view, turn)
        if sig in self.probe_cache:
            return choice

        boss = turn == 14
        n_samples = self.genome.boss_samples if boss else self.genome.samples
        n_width = self.genome.boss_width if boss else min(3, self.genome.width)
        seeds = worlds(turn, n_samples)

        base = trials.probes(view, seeds, [choice])
        risky = any(not row[0][4] if boss else row[0][0] < s["lp"] for row in base)
        indices = [choice]
        if risky:
            indices += tactical_options(self, view, n_width)
        if len(indices) > 1:
            try:
                others = trials.probes(view, seeds, indices[1:])
            except EngineRejected as exc:
                if "TEMP_NOT_EMPTY" not in str(exc):
                    raise
                valid, others = [choice], [[] for _ in seeds]
                for i in indices[1:]:
                    try:
                        single = trials.probes(view, seeds, [i])
                    except EngineRejected as err:
                        if "TEMP_NOT_EMPTY" not in str(err):
                            raise
                        continue
                    valid.append(i)
                    for dest, src in zip(others, single):
                        dest.extend(src)
                indices = valid
            for r, extra in zip(base, others):
                r.extend(extra)

        def score(col):
            if boss:
                return sum(int(x[4]) for x in col), sum(x[2] for x in col)
            return sum(x[0] > 0 for x in col), sum(x[0] for x in col)

        scores = list(map(score, zip(*base)))
        winner = max(range(len(scores)), key=scores.__getitem__)
        self.probe_cache[sig] = scores[winner]
        self.log.append(
            dict(
                round=turn,
                kind="战斗",
                samples=len(seeds),
                actions=[decode(view.actions[i]) for i in indices],
                scores=scores,
                winner=winner,
            )
        )
        if winner != 0:
            if boss and self.boss_probe_count + 1 < self.genome.boss_probe_steps:
                self.boss_probe_count += 1
            else:
                self.finish = True
        return indices[winner]
