"""Solo preparation. Project visible choices, then replan after each legal action."""
from collections import Counter
from .roster import Roster, decode, _coverage

# target core, opening command, minimum turn for levels 2..6
LINES = {
    "snow": ("kjeragShip", "band_kjerag", (3, 5, 7, 9, 11)),
    "rush": ("kjeragShip", "band_kjerag", (2, 3, 5, 7, 9)),
    "low": ("siracusaShip", "band_siracusa", (3, 8, 10, 12, 13)),
    "sea": ("iberiaShip", "band_weakness", (3, 5, 7, 9, 11)),
    "hammer": ("victoriaShip", "band_harold", (3, 5, 7, 9, 11)),
    "forge": ("victoriaShip", "band_victoria", (3, 5, 7, 9, 11)),
    "guard": ("victoriaShip", "band_sarkazb", (3, 5, 7, 9, 11)),
    "court": ("victoriaShip", "band_ioleta", (3, 5, 7, 9, 11)),
    "quick": ("victoriaShip", "band_harold", (2, 4, 6, 8, 10)),
    "spread": ("victoriaShip", "band_harold", (3, 5, 7, 9, 11)),
    "engine": ("victoriaShip", "band_harold", (3, 5, 7, 9, 11)),
    "reserve": ("victoriaShip", "band_sarkazb", (3, 5, 7, 9, 11)),
    "stack": ("victoriaShip", "band_harold", (3, 5, 6, 10, 12)),
    "supply": ("victoriaShip", "band_harold", (3, 5, 6, 10, 12)),
    "anvil": ("victoriaShip", "band_victoria", (3, 5, 6, 10, 12)),
    "pivot": ("victoriaShip", "band_harold", (3, 5, 6, 10, 12)),
    "elite": ("kjeragShip", "band_ioleta", (3, 6, 8, 10, 12)),
    "safe": ("kjeragShip", "band_sarkazb", (3, 5, 7, 9, 11)),
    "arts": ("arcaneShip", "band_sarkazb", (3, 5, 7, 9, 11)),
}


def boss_tiles(wave):
    """Translate the solo left field. Weight static exposure or the patrol corridor."""
    tiles = Counter()
    for spawn in wave["spawns"]:
        if spawn.get("tag") != "boss":
            continue
        route = wave["routes"][spawn["routeIndex"]]
        r, c = route["start"]
        tiles[r+7, c] += 1.
        points = [s["p"] for s in route.get("steps", []) if s["t"] == "patrol"]
        for (a, b), (x, y) in zip(points, points[1:]):
            n = max(abs(a-x), abs(b-y), 1)
            for i in range(n+1):
                tiles[7+round(a+(x-a)*i/n), round(b+(y-b)*i/n)] += 8/(n+1)
    return tiles


def level_margin(turn, level, price, funds, income, schedule, danger):
    """Three-turn opportunity cost of upgrading now versus delaying by one or two rounds."""
    if level > len(schedule) or price > funds or turn >= 14:
        return -100.
    # Evaluate reachable upgrade dates with non-bankable income and declining upgrade cost.
    def score(delay):
        at = turn + delay
        cost = max(0, price-delay)
        if at > 13 or (delay and cost > income[at]):
            return -100.
        horizon = min(14, turn+2)
        access = sum(.88**(r-turn) * (3.2 if r >= schedule[level-1] else .3)
                     for r in range(at, horizon+1))
        return access - .46*cost*.88**delay - (1.5 if not delay and danger else 0)
    return score(0) - max(score(1), score(2), 0.)


class Operations(Roster):
    strategy = True

    def __init__(self, catalog, tables, stage, line):
        super().__init__(catalog, tables, stage)
        self.line = line
        self.core, self.band, self.schedule = LINES[line]
        self.tables = tables
        self.target = Counter()
        self.route_only = False
        self.supply = line in ("supply", "anvil", "pivot")
        self.build = self.supply or line in ("spread", "engine", "reserve", "stack")
        self.discount = False
        self.ratings = {}
        self.bonds = {k: tuple(v.get("bonds") or ()) for k, v in self.cards.items()}
        self.counts = Counter()
        self.memo = {}
        self.notes = {}

    def observe_public(self, state):
        # Only the displayed selection, reward choices and current boss identity.
        m, player = state["match"], state["players"][0]
        self.groups = (m.get("bondChoice") or {}).get("groups", [])
        self.reward = (player.get("offers") or [{}])[0].get("slots", [])
        self.layers = {k: v.get("layers", 0) for k, v in player["bonds"].items()}
        if m["round"] >= 14 and m["round"] != self.round:
            key = m["hiddenBossId" if m["round"] == 15 else "bossId"]
            template = self.tables["config"]["modes"][self.mode]["rounds"][str(m["round"])]["bossTemplates"][key]
            self.target = boss_tiles(self.tables["waves"][template])
            self.fit.cache_clear()

    def act(self, view):
        s = view.state
        if s["round"] != self.round:
            self.discount = s.get("bandId") == "band_kjerag"
        self.counts = Counter(p["id"] for p in s["board"].values() if p and p["id"] in self.units)
        self.ratings = {}
        self.memo = {}
        if view.actions[0].startswith('["pickBondGroup"'):
            return max(range(len(view.actions)), key=lambda i:
                       self.core in self.groups[decode(view.actions[i])[1]])
        if view.actions[0].startswith('["pickBand"'):
            return max(range(len(view.actions)), key=lambda i:
                       (decode(view.actions[i])[1] == self.band, decode(view.actions[i])[1] == "band_weakness"))
        if self.reward:
            opts = [(self.rating(self.reward[decode(label)[1]]["id"]), i)
                    for i, label in enumerate(view.actions) if label.startswith('["pickReward"')
                    and self.reward[decode(label)[1]].get("id") in self.units]
            if opts:
                return max(opts)[1]
        action = super().act(view)
        cmd, *args = decode(view.actions[action])
        if cmd == "buy":
            k = s["shop"]["slots"][args[0]]["id"]
            if self.core in self.bonds.get(k, ()):
                self.discount = False
        if cmd == "end":
            self.notes[s["round"]] = dict(line=self.line, core=self.core, level=s["shop"]["level"],
                                         layers=self.layers.get(self.core, 0), target=list(self.target),
                                         members=sum(self.core in self.bonds[k] for k in self.counts))
        return action

    def rating(self, key):
        if key in self.ratings:
            return self.ratings[key]
        u = self.units[key]
        name = self.cards[key]["name"]
        synergy = self.core in self.bonds[key]
        score = (.9*u.tier + 3.7*u.golden + min(3.5, u.dps/210) + min(1.7, u.endurance/2300)
                 + .13*min(12, len(u.ranges)) + .7*u.airborne + .8*(u.damage == "arts"))
        if u.damage == "heal":
            score = 2 + .9*u.tier + 2*u.golden
        if synergy:
            score += 2.3 + min(2, self.layers.get(self.core, 0)/50)
        if name in ("卡达", "拉普兰德", "陨星", "复奏", "蓝毒", "逻各斯", "圣聆初雪", "凛御银灰", "灵知", "棘刺", "艾雅法拉"):
            score += 2.3
        if name in ("铃兰", "初雪", "华法琳", "浊心斯卡蒂") and self.target:
            score += 2.
        if self.build:
            score += {"涤火杰西卡": 5, "水灯心": 3, "维娜·维多利亚": 4,
                      "Miss.Christine": 2, "哈洛德": 2, "逻各斯": 3, "酒神": 2,
                      "凯瑟琳": 1, "灵知": 1.5, "慕斯": 1}.get(name, 0)
        if self.supply and name in ("凯瑟琳", "哈洛德", "水灯心"):
            score += 1.6
        self.ratings[key] = score
        return score

    def synergy(self, ids):
        unique = frozenset(ids)
        if unique not in self.memo:
            counts = Counter(b for k in unique for b in self.bonds[k])
            bonus = 0.
            for b, n in counts.items():
                if b == "soloShip":
                    bonus += 2*(n == 1)
                    continue
                rule = self.tables["bonds"][b]
                if rule.get("countsGoldenOnly") or rule["countMode"] != "BOARD":
                    continue
                if b == self.core:
                    bonus += 3*(n >= 3) + 9*(n >= 6) + min(n, 6)
                elif b in ("arcaneShip", "skillfulShip", "preciShip", "docShip", "steadShip"):
                    bonus += 2*sum(n >= t for t in rule["thresholds"])
            self.memo[unique] = bonus
        return self.memo[unique]

    def delta(self, new, old):
        remaining = self.counts.copy()
        if old:
            remaining[old] -= 1
            if remaining[old] == 0:
                del remaining[old]
        return self.synergy(remaining.keys() | {new}) - self.synergy(self.counts)

    def _fit(self, ident, r, c, direction, boss, lower_only):
        score = super()._fit(ident, r, c, direction, boss, lower_only)
        if boss and self.target and not self.route_only:
            cover = _coverage(self.units[ident], r, c, direction)
            score += 10*sum(self.target[t] for t in cover)/sum(self.target.values())
        return score

    def gear_gain(self, ident, unit):
        gain = super().gear_gain(ident, unit)
        if unit.damage == "heal":
            return .55*gain
        return gain * (1 + .45*unit.golden + .2*unit.airborne)

    def allocate(self, matrix, slots, field):
        if not self.build:
            return
        for j, loc in enumerate(slots):
            card = field[loc]
            first = not any(card["items"]) and slots.index(loc) == j
            main = self.core in self.bonds[card["id"]]
            for row in matrix:
                if row[j] > 0:
                    row[j] = row[j]*(1.6 if main else 1.) + first*(2.5 if main else .5)

    def manage(self, s, field, bench, offers, basic, counts, strength, sale, merge):
        shop, funds = s["shop"], s["funds"]
        space = s["hand"].count(None)
        level = shop["level"]
        if merge is not None:
            return merge
        if self.build and self.line != "spread" and self.round >= 5:
            # Free capital for a visible core or the last copy. No hidden shop draws.
            for slot in shop["slots"]:
                if not slot or slot.get("sold") or slot.get("id") not in self.units:
                    continue
                key = slot["id"]
                gap = self.units[key].price-funds
                if not (0 < gap <= 3 and (counts[key] == 2 or
                       (self.core in self.bonds[key] and not counts[key]))):
                    continue
                if sale[1] is not None and sale[0] > -10 and self.sales < 3 and len(bench) >= gap:
                    self.sales += 1
                    return sale[1]
                if "freeze" in basic and not shop["frozen"] and self.round < 14 and funds < 3:
                    return basic["freeze"]
        if space <= 1 and sale[1] is not None and self.sales < 5:
            self.sales += 1
            return sale[1]
        full = len(field) >= self.catalog.deploy_cap
        danger = s["lp"] <= 10 or len(field) < min(5, self.round+1)
        bare = sum(self.core in self.bonds[p["id"]] and not any(p["items"]) for p in field.values())
        best = (-1, None)
        for key, entries in offers.items():
            cost = entries[0][1]
            if key in self.units:
                main = self.core in self.bonds[key]
                if main and self.discount:
                    cost = 1
                score = self.rating(key)
                if full:
                    score = max(score - strength[k] + self.delta(key, p["id"]) for k, p in field.items())
                if counts[key] and self.round < 14 and space:
                    score = max(score, (.22 + .2*main)*self.rating(key) + 2*(counts[key] == 2))
                if main and cost == 1 and self.round < 14:
                    score += 5
            else:
                score = max((self.gear_gain(key, self.units[p["id"]]) for p in field.values()
                             if len(p["items"]) < 2), default=0)
                if self.supply and score and bare and self.round >= 4:
                    score += min(4, 1.2*bare) + (2 if "重锤" in self.items[key]["name"] else 0)
            score -= cost*.35
            if score > best[0]:
                best = score, entries[0][0]
        if "levelUp" in basic and self.round >= self.schedule[level-1] and len(field) >= min(4,self.round):
            margin = level_margin(self.round, level, shop["upgradePrice"], funds,
                                  self.economy["income"], self.schedule, danger)
            if self.line == "pivot" and level == 4 and self.round < 12 and (
                self.layers.get(self.core,0) < 75 or self.round < 11 and bare >= 2
            ):
                margin = -1
            if margin > 0 and (best[0] < 6 or self.round > self.schedule[level-1]):
                return basic["levelUp"]
        if best[0] > .2:
            return best[1]
        if "refresh" in basic and not shop["frozen"] and self.refreshes < 8 and (shop["freeRefreshes"] or funds >= 3):
            self.refreshes += 1
            return basic["refresh"]
        return None
