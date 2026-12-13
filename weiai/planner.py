"""Pure single-shop optimization. No simulator state, UI or device dependencies."""
from dataclasses import asdict, dataclass, field
from itertools import combinations, product
import json
from math import isfinite

from .combat import Placement, bond_snapshot, contribution, deploy, options
from .packs import Pack


@dataclass(frozen=True)
class Position:
    enemy: str
    gold: int
    field: tuple[str, ...]
    shop: tuple[str, ...]
    lane: str = ""
    equipment: tuple[str, ...] = ()
    layers: tuple[tuple[str, int], ...] = ()
    wave_size: int = 8

    def validate(self, pack: Pack):
        if self.enemy not in pack.enemies or type(self.gold) is not int or not 0 <= self.gold <= 999:
            raise ValueError("敌人或金币无效")
        if len(self.field) > pack.capacity or len(self.shop) > pack.shop_size:
            raise ValueError("超出版本部署或商店容量")
        ids = self.field + self.shop
        if set(ids) - pack.units.keys() or len(set(ids)) != len(ids):
            raise ValueError("存在未知或重复干员")
        if not isinstance(self.lane, str) or (self.lane and self.lane not in pack.lanes):
            raise ValueError("找不到指定的地图路线")
        if (len(self.equipment) > 2 or len(set(self.equipment)) != len(self.equipment)
                or set(self.equipment) - pack.gear.keys()):
            raise ValueError("请选择至多两件不同的可用装备")
        if len(dict(self.layers)) != len(self.layers) or any(
            b not in pack.bonds or type(n) is not int or not 0 <= n <= 999 for b, n in self.layers
        ):
            raise ValueError("盟约层数无效")
        if type(self.wave_size) is not int or not 1 <= self.wave_size <= 24:
            raise ValueError("测试波次只支持 1 至 24 个敌人")

    def dump(self, pack: Pack):
        self.validate(pack)
        return json.dumps(dict(schema=2, version=pack.version, digest=pack.digest, position=asdict(self)),
                          ensure_ascii=False, indent=2)

    @classmethod
    def restore(cls, text: str, packs: list[Pack]):
        doc = json.loads(text)
        if doc["schema"] not in (1, 2):
            raise ValueError("不支持的局面格式")
        for pack in packs:
            digest = pack.legacy_digest if doc["schema"] == 1 else pack.digest
            if pack.version == doc["version"] and digest and digest == doc["digest"]:
                data = doc["position"]
                if not all(isinstance(data[key], list) for key in ("field", "shop")):
                    raise ValueError("阵容和商店必须是列表")
                base = data["enemy"], data["gold"], tuple(data["field"]), tuple(data["shop"])
                if doc["schema"] == 1:
                    pos = cls(*base)
                else:
                    pos = cls(*base, data["lane"], tuple(data["equipment"]),
                              tuple((b, n) for b, n in data["layers"]), data["wave_size"])
                pos.validate(pack)
                return pack, pos
        raise ValueError("找不到完全匹配的版本和数据指纹，请载入原数据包")


@dataclass(frozen=True)
class Metrics:
    damage: float
    healing: float
    defense: float
    levels: dict[str, int]

    @property
    def components(self):
        return {"普攻": self.damage / 100, "治疗": self.healing / 160, "前排": self.defense,
                "盟约档位": 0.5 * sum(self.levels.values())}

    @property
    def score(self):
        return sum(self.components.values())


@dataclass(frozen=True)
class Plan:
    buy: tuple[str, ...]
    bench: tuple[str, ...]
    cost: int
    metrics: Metrics
    places: dict[str, Placement] = field(default_factory=dict)
    items: dict[str, tuple[str, ...]] = field(default_factory=dict)
    bonds: dict = field(default_factory=dict)


def explain_difference(first: Plan, other: Plan) -> str:
    left, right = first.metrics.components, other.metrics.components
    delta = {key: left[key] - right[key] for key in left}
    if abs(first.metrics.score - other.metrics.score) < 0.05:
        return "两套方案评分接近。相同分数优先节省金币，再减少购买数量。"
    gains = max(delta, key=delta.get)
    losses = min(delta, key=delta.get)
    text = f"首选主要靠{gains}领先（+{delta[gains]:.1f} 分）"
    if delta[losses] < -0.05:
        text += f"，代价是{losses}减少 {abs(delta[losses]):.1f} 分"
    return text + "。"


def allocate(lineup, equipment, limit, score):
    """Exact allocation of up to two owned items, allowing unequipped items."""
    best_gain = 0.
    assignment = {}
    if not equipment or not lineup:
        return assignment
    gains = {}
    for count in range(1, min(limit, len(equipment)) + 1):
        for items in combinations(equipment, count):
            for key in lineup:
                gains[key, items] = score(key, items) - score(key, ())
                if gains[key, items] > best_gain:
                    best_gain = gains[key, items]
                    assignment = {key: items}
    if len(equipment) == 2 and limit:
        first, second = equipment
        for a, b in product(lineup, repeat=2):
            if a != b:
                gain = gains[a, (first,)] + gains[b, (second,)]
                if gain > best_gain:
                    best_gain = gain
                    assignment = {a: (first,), b: (second,)}
    return assignment


def solve(pack: Pack, pos: Position) -> list[Plan]:
    """Best field assignment for each affordable purchase subset, including pass."""
    pos.validate(pack)
    enemy = pack.enemies[pos.enemy]
    layers = dict(pos.layers)
    lane = pack.lanes.get(pos.lane)
    choices = {k: options(pack.units[k], lane, enemy) for k in pos.field + pos.shop} if lane else {}
    cache = {}

    def evaluate(lineup, buy, bench, cost):
        snapshot = bond_snapshot(pack, lineup, bench, layers)
        levels = {key: info["tier"] for key, info in snapshot.items()}
        active = tuple(sorted((key, n) for key, n in levels.items() if n))
        places = deploy(pack, lineup, choices) if lane else {}

        def stats(key, items):
            token = (key, active, items)
            if token not in cache:
                cache[token] = contribution(pack, key, enemy, active, layers, items)
            return cache[token]

        def adjusted(key, items):
            row = stats(key, items)
            factor = places[key].factor if lane else 1.
            tank = row.defense
            if lane and places[key].tile not in lane.path:
                tank = 0.
            return row.damage * factor, row.healing, tank

        def score(key, items):
            return Metrics(*adjusted(key, items), {}).score

        assigned = allocate(lineup, pos.equipment, pack.equip_limit, score)
        totals = [0., 0., 0.]
        for key in lineup:
            for i, value in enumerate(adjusted(key, assigned.get(key, ()))):
                totals[i] += value
        metrics = Metrics(*totals, levels)
        if not isfinite(metrics.score):
            raise ValueError("非法评分数据")
        return Plan(buy, bench, cost, metrics, places, assigned, snapshot)
    plans = []
    for count in range(min(len(pos.shop), pack.capacity) + 1):
        for buy in combinations(pos.shop, count):
            cost = sum(pack.units[key].cost for key in buy)
            if cost > pos.gold:
                continue
            removed = max(0, len(pos.field) + count - pack.capacity)
            best = None
            for bench in combinations(pos.field, removed):
                lineup = tuple(u for u in pos.field if u not in bench) + buy
                plan = evaluate(lineup, buy, bench, cost)
                if best is None or plan.metrics.score > best.metrics.score:
                    best = plan
            plans.append(best)
    return sorted(plans, key=lambda plan: (-plan.metrics.score, plan.cost, len(plan.buy)))
