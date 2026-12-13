"""Solo preparation planner. Inputs: public board geometry, seat view and static tables."""
from collections import Counter
from functools import lru_cache
from itertools import combinations
import json

from agents.heuristic_v2 import HeuristicV2, _coverage
from agents.heuristic import HeuristicConfig

from simulator.runtime import SOLO_MODE as MODE
decode = lru_cache(maxsize=65536)(json.loads)


def matching(values):
    """Maximum additive utility assignment, with a private skip column per item."""
    if not values:
        return []
    n, width = len(values), len(values[0])
    m = width + n
    u, v = [0.] * (n+1), [0.] * (m+1)
    owner, prev = [0] * (m+1), [0] * (m+1)
    for i in range(1, n+1):
        owner[0] = i
        j = 0
        cost = [float("inf")] * (m+1)
        used = set()
        while owner[j]:
            used.add(j)
            r = owner[j]
            for k in range(1, m+1):
                if k in used:
                    continue
                benefit = values[r-1][k-1] if k <= width else 0.
                delta = -benefit - u[r] - v[k]
                if delta < cost[k]:
                    cost[k], prev[k] = delta, j
            nxt = min((k for k in range(1, m+1) if k not in used), key=cost.__getitem__)
            step = cost[nxt]
            for k in range(m+1):
                if k in used:
                    u[owner[k]] += step
                    v[k] -= step
                else:
                    cost[k] -= step
            j = nxt
        while j:
            owner[j] = owner[prev[j]]
            j = prev[j]
    return [(owner[k]-1, k-1) for k in range(1, width+1)
            if owner[k] and values[owner[k]-1][k-1] > 0]


def merge_target(row, economy):
    if row.get("isGolden"):
        return None
    if "itemType" in row:
        if row["itemType"] != "EQUIP" or not row.get("mergeable"):
            return None
        need = row.get("upgradeNum") or economy["itemMergeCount"]
    else:
        need = (row.get("upgradeNum") or economy.get("mergeCountOverrides", {}).get(row["baseId"])
                or economy["mergeCount"])
    target = row.get("upgradeChessId") or row.get("goldenId")
    return (need, target) if need > 1 and target else None


def purchase_group(offers, owned, upgrades, funds, space, value):
    """Enumerate same-card completion bundles; the engine rechecks each acquisition."""
    best, action = 0., None
    for ident, entries in offers.items():
        if ident not in upgrades:
            continue
        need, target = upgrades[ident]
        count = need - owned[ident]
        if not 1 <= count <= min(space+1, len(entries)):
            continue
        for bundle in combinations(entries, count):
            price = sum(cost for _, cost in bundle)
            gain = value(ident, target) - .35 * price
            if price <= funds and gain > best:
                best, action = gain, bundle[0][0]
    return action


class Roster:
    strategy = False
    def __init__(self, catalog, tables, stage):
        self.catalog = catalog
        self.mode = tables.get("soloMode", MODE)
        self.base = HeuristicV2(catalog, self.mode, HeuristicConfig())
        self.units = catalog.units
        self.economy = tables["config"]["economy"]
        self.items = tables["items"]
        self.cards = tables["chess"]
        self.upgrades = {k: info for k, row in (self.cards | self.items).items()
                         if (info := merge_target(row, self.economy))}
        self.paths = {}
        paths = tables["stages"][stage]["groundPaths"]
        self.lower = Counter(map(tuple, paths.get("9,10->9,2", ())))
        for boss, starts in [(False, ("9,10", "12,10")), (True, ("2,10", "5,10"))]:
            target = "1,3" if boss else "9,2"
            self.paths[boss] = Counter((r + (7 if boss else 0), c) for start in starts
                                       for r, c in paths.get(start+"->"+target, ()))
        self.round = None
        self.fit = lru_cache(maxsize=4096)(self._fit)

    def _fit(self, ident, r, c, direction, boss, lower_only):
        unit = self.units[ident]
        path = self.paths[boss]
        cover = _coverage(unit, r, c, direction)
        # Cover both entrances. Ground blockers hold choke points; protect ranged damage.
        if lower_only:
            path = self.lower
        score = sum(min(1.3, path[t]) * (1 + .12*(t[1]-6)) for t in cover) / max(2, len(cover)**.5)
        if unit.block and self.cards[ident]["position"] == "MELEE":
            score += min(2, unit.block) * min(1, path[r, c])
        return score - .12 * abs(c-7) + .25*(direction == "RIGHT")

    def gear_gain(self, ident, unit):
        gear = self.catalog.gear.get(ident)
        if not gear or not gear.wearable:
            return 0.
        bb = self.items[ident].get("params") or {}
        power = gear.attack + bb.get("attack_speed", 0)/100 + max(0, bb.get("damage_scale", 1)-1)
        return (power * unit.dps / 100 + max(0, gear.defense + .4*gear.block)
                * (2 if unit.block >= 2 else .25) + .04*unit.tier)

    def act(self, view):
        s = view.state
        if '["end"]' not in view.actions:
            return self.base.act(view)
        if self.round != s["round"]:
            self.round, self.moves, self.refreshes, self.sales, self.steps = s["round"], 0, 0, 0, 0
            self.swaps = set()
        self.steps += 1
        end = view.actions.index('["end"]')
        if self.steps > 38:
            return end
        boss = self.round >= self.catalog.boss_rounds[self.mode]
        board = {"board/"+k: p for k, p in s["board"].items() if p}
        inventory = {f"{zone}/{i}": p for zone in ("hand", "temp")
                     for i, p in enumerate(s[zone]) if p}
        pieces = board | inventory
        field = {k: p for k, p in board.items() if p["id"] in self.units}
        bench = {k: p for k, p in inventory.items() if p["id"] in self.units}
        counts = Counter(p["id"] for p in pieces.values())
        counts.update(it["id"] for p in pieces.values() for it in p["items"] if it)
        roles = Counter(self.units[p["id"]].damage for p in field.values())
        funds, shop = s["funds"], s["shop"]
        space = s["hand"].count(None)

        def value(ident):
            u = self.units[ident]
            if self.strategy:
                return self.rating(ident)
            if u.damage == "heal":
                return 3 + u.tier + 2*u.golden
            return (1.3*u.tier + 2.5*u.golden + min(4, u.dps/190) + min(2, u.endurance/2000)
                    + .14*min(12, len(u.ranges)) + .7*u.airborne + .7*(u.damage == "arts"))

        strength = {k: value(p["id"]) + sum(self.gear_gain(it["id"], self.units[p["id"]])
                    for it in p["items"] if it) for k, p in (field | bench).items()}
        tiles = {k: tuple(map(int, k[6:].split(","))) for k in field}

        def fit(ident, r, c, d):
            if self.units[ident].damage == "heal":
                cover = _coverage(self.units[ident], r, c, d)
                return sum(t in cover for t in tiles.values()) * .6
            return self.fit(ident, r, c, d, boss, self.round <= 3)

        old = {k: fit(p["id"], *tiles[k], p.get("dir") or "RIGHT") for k, p in field.items()}
        deploy, adjust, sale = (0., None), (.3, None), (float("-inf"), None)
        offers, legal, basic = {}, {}, {}
        changes = {}
        for i, label in enumerate(view.actions):
            cmd, *args = decode(label)
            if cmd == "move":
                src, dest = args[:2]
                if dest["area"] != "board" or src not in strength:
                    continue
                r, c = dest["row"], dest["col"]
                loc = f"board/{r},{c}"
                if src in bench and (loc not in board or loc in field):
                    incoming = self.units[bench[src]["id"]].damage == "heal"
                    outgoing = loc in field and self.units[field[loc]["id"]].damage == "heal"
                    healers = roles["heal"] - outgoing
                    gain = strength[src] - strength.get(loc, -15)
                    gain += (incoming - outgoing) * (3 if healers == 0 else -3)
                    if self.strategy:
                        pair = bench[src]["id"], field[loc]["id"] if loc in field else None
                        if pair not in changes:
                            changes[pair] = self.delta(*pair)
                        gain += changes[pair]
                    if loc in field and (src, loc) in self.swaps:
                        continue
                    if loc in field and gain < .65:
                        continue
                    score = gain + .4 * (fit(pieces[src]["id"], r, c, args[2]) - old.get(loc, 0))
                    if score > deploy[0]:
                        deploy = score, i
                elif src in field and self.moves < (10 if boss and self.strategy else 3) and (loc == src or loc not in board):
                    gain = fit(field[src]["id"], r, c, args[2]) - old[src]
                    if gain > adjust[0]:
                        adjust = gain, i
            elif cmd == "equip" and len(args) == 2 and args[0] in inventory and args[1] in field:
                legal[tuple(args)] = i
            elif cmd == "buy":
                slot = shop["slots"][args[0]]
                key = slot["id"]
                card = self.units.get(key) or self.catalog.gear.get(key)
                if card:
                    offers.setdefault(key, []).append((i, card.price))
            elif cmd == "sell" and args[0] in bench:
                k = args[0]
                p = bench[k]
                penalty = 4*(counts[p["id"]] > 1) + 5*bool(p["items"])
                sale = max(sale, (-strength[k]-penalty, i))
            else:
                basic[cmd] = i

        if "pickReward" in basic:
            return basic["pickReward"]
        if deploy[1] is not None:
            _, src, dest, *_ = decode(view.actions[deploy[1]])
            self.swaps.add((src, f"board/{dest['row']},{dest['col']}"))
            return deploy[1]

        def upgrade_value(key, target):
            if target in self.units:
                return value(target) - .5*value(key)
            return max((self.gear_gain(target, self.units[p["id"]]) for p in field.values()), default=0)

        merge = purchase_group(offers, counts, self.upgrades, funds, space, upgrade_value)
        if self.strategy:
            choice = self.manage(s, field, bench, offers, basic, counts, strength, sale, merge)
            if choice is not None:
                return choice
            merge = None
        if merge is not None:
            return merge
        if legal:
            items = sorted({k for k, _ in legal})
            slots = [k for k, p in field.items() for _ in range(
                self.economy["equipPerChess"] - sum(bool(x) for x in p["items"]))]
            matrix = [[self.gear_gain(inventory[k]["id"], self.units[field[l]["id"]])
                       if (k, l) in legal else 0. for l in slots] for k in items]
            if self.strategy:
                self.allocate(matrix, slots, field)
            pairs = matching(matrix)
            if pairs:
                a, b = max(pairs, key=lambda pair: matrix[pair[0]][pair[1]])
                return legal[items[a], slots[b]]
        if self.strategy:
            if adjust[1] is not None:
                self.moves += 1
                return adjust[1]
            return end
        if space < 2 and sale[1] is not None and self.sales < 3 and sale[0] > -12:
            self.sales += 1
            return sale[1]
        if not boss and "levelUp" in basic and len(field) >= max(4, min(6, self.round)):
            return basic["levelUp"]
        best = (0., end)
        for key, entries in offers.items():
            if key in self.units:
                threshold = min((strength[k] for k in field), default=0) if len(field) >= self.catalog.deploy_cap else 0
                worth = value(key) - threshold
                if counts[key] and not boss and space >= 2:
                    worth = max(worth, .35*value(key))
                elif threshold and worth < .65:
                    continue
            else:
                worth = max((self.gear_gain(key, self.units[p["id"]]) for p in field.values()
                             if len(p["items"]) < self.economy["equipPerChess"]), default=0.)
                if worth < .35:
                    continue
            best = max(best, (worth, entries[0][0]))
        if best[0] > 0:
            return best[1]
        if "refresh" in basic and self.refreshes < 3 and (shop["freeRefreshes"] or funds >= 4):
            self.refreshes += 1
            return basic["refresh"]
        if adjust[1] is not None:
            self.moves += 1
            return adjust[1]
        return end
