"""Rule-based policy with visible board upgrades, roles, and spending priorities."""
from collections import Counter
from itertools import chain
import json

from environments import PlayerView

from .catalog import Gear, SeasonCatalog, Unit
from .heuristic import HeuristicConfig, _priority


_UNKNOWN = Unit()
_FACING = {
    "RIGHT": lambda r, c: (r, c),
    "UP": lambda r, c: (c, -r),
    "LEFT": lambda r, c: (-r, -c),
    "DOWN": lambda r, c: (-c, r),
}


def _coverage(unit: Unit, row: int, col: int, direction: str) -> set[tuple[int, int]]:
    return {(row + dr, col + dc) for dr, dc in
            (_FACING[direction](*offset) for offset in unit.ranges)}


def _gear_value(item: Gear | None, unit: Unit) -> float:
    if not item or not item.wearable:
        return 0
    return (4 * item.attack * min(2, 0.5 + unit.dps / 550) +
            (2 if unit.block >= 2 else 0.7) * item.defense +
            (1.5 if unit.block >= 2 else 0.3) * item.block)


class HeuristicV2:
    def __init__(self, catalog: SeasonCatalog, mode: str, config: HeuristicConfig) -> None:
        self.catalog = catalog
        self.boss_round = catalog.boss_rounds.get(mode, 14)
        self.config = config
        self.reset(0)

    def reset(self, seed: int) -> None:
        self._round: int | None = None
        self._paid_refreshes = 0
        self._repositions = 0

    def act(self, view: PlayerView) -> int:
        state = view.state
        round_no = state["round"]
        if round_no != self._round:
            self._round, self._paid_refreshes, self._repositions = round_no, 0, 0
        acts = [json.loads(label) for label in view.actions]
        inventory = {f"{area}/{i}": p for area in ("hand", "temp")
                     for i, p in enumerate(state[area]) if p}
        board = {f"board/{pos}": p for pos, p in state["board"].items() if p}
        bench = {loc: p for loc, p in inventory.items() if p["kind"] == "chess"}
        deployed = {loc: p for loc, p in board.items() if p["kind"] == "chess"}
        units, gear = self.catalog.units, self.catalog.gear
        copies = Counter(p["id"] for p in chain(bench.values(), deployed.values()))
        tiles = {loc: tuple(int(n) for n in loc[6:].split(",")) for loc in deployed}
        profiles = {loc: units.get(piece["id"], _UNKNOWN) for loc, piece in deployed.items()}
        open_for_bench = any(
            cmd == "move" and args[0] in bench and args[1]["area"] == "board"
            and f'board/{args[1]["row"]},{args[1]["col"]}' not in board
            for cmd, *args in acts
        )
        full = len(deployed) >= self.catalog.deploy_cap and not open_for_bench
        shop, funds = state["shop"], state["funds"]
        boss = round_no == self.boss_round
        economy = self.config.economy
        reserve = economy.reserve if state["bandId"] in self.catalog.carryover_bands else 0
        ready_to_level = len(deployed) >= min(4, max(2, economy.min_deployed_to_save, round_no))
        temp_blocks_end = '["end"]' not in view.actions and any(state["temp"])
        hand_full = all(state["hand"])

        def value(ident: str, exclude: str | None = None) -> float:
            unit = units.get(ident, _UNKNOWN)
            peers = [p for k, p in profiles.items() if k != exclude]
            score = 1.15 * unit.tier + 1.65 * unit.golden
            if unit.damage == "heal":
                return score + (2.5 if len(peers) >= 2 and not any(p.damage == "heal" for p in peers) else -2.0)
            score += min(3, unit.dps / 240) + min(1.8, unit.endurance / 2000)
            score += 0.35 * min(4, len(unit.ranges) / 3)
            if unit.block >= 2:
                score += (2.3 if not any(p.block >= 2 for p in peers) else 0.5)
            if unit.damage == "arts":
                score += 1.1 if not any(p.damage == "arts" for p in peers) else 0.4
            if unit.airborne and not any(p.airborne and p.damage != "heal" for p in peers):
                score += 1.05
            if boss:
                score += min(2, unit.dps / 400)
            return score + 0.25 * _priority(self.config.lineup, ident)

        def position_score(unit: Unit, row: int, col: int, direction: str, exclude: str) -> float:
            cover = _coverage(unit, row, col, direction)
            if unit.damage == "heal":
                return 0.6 * sum(1.3 if profiles[k].block >= 2 else 0.65 for k, tile in tiles.items()
                                 if k != exclude and tile in cover)
            # Generic entrance-side lane prior. It does not select the actual stage or boss.
            score = sum(0.20 if c >= 7 else 0.10 for r, c in cover if 9 <= r <= 12 and 3 <= c <= 10)
            score -= 0.07 * (abs(row - 10) + abs(col - 7))
            if unit.block >= 2:
                score += 0.12 * col
            return score

        lowest = min((value(p["id"], k) for k, p in deployed.items()), default=0)

        def rank(action: list) -> tuple[int, float]:
            cmd, *args = action
            if cmd == "pickBand":
                return 100, (20 * _priority(self.config.bands, args[0])
                             + self.catalog.starting_life.get(args[0], 0))
            if cmd in ("infoReady", "skipBand", "pickBondGroup", "pickCard",
                       "pickReward", "pickDiy", "pickCommand", "pickPersonalChoice"):
                return 95, -len(args[0]) if cmd == "pickDiy" else 0
            if cmd == "move":
                source, target = args[:2]
                if target["area"] == "board":
                    r, c = target["row"], target["col"]
                    dest = f"board/{r},{c}"
                    if (temp_blocks_end and source.startswith("temp/") and dest not in board
                            and inventory[source]["kind"] == "token"):
                        return 91, 0
                    if source in bench and (dest not in board or dest in deployed):
                        ident = bench[source]["id"]
                        unit = units.get(ident, _UNKNOWN)
                        fit = position_score(unit, r, c, args[2], dest)
                        if dest not in board:
                            return 90, value(ident) + fit
                        previous = deployed[dest]
                        old = units.get(previous["id"], _UNKNOWN)
                        wear = sum(max(0, _gear_value(gear.get(item["id"]), old))
                                   for item in previous["items"] if item)
                        gain = (value(ident, dest) - value(previous["id"], dest) - wear
                                + fit - position_score(old, r, c, previous.get("dir") or "RIGHT", dest))
                        if gain > 1:
                            return 85, gain
                    if source in deployed and self._repositions < 2 and (dest == source or dest not in board):
                        old_r, old_c = tiles[source]
                        unit = profiles[source]
                        old = position_score(unit, old_r, old_c, deployed[source].get("dir") or "RIGHT", source)
                        gain = position_score(unit, r, c, args[2], source) - old
                        if gain > 0.55:
                            return 62, gain
                if (source.startswith("temp/") and target["area"] == "hand"
                        and state["hand"][target["idx"]] is None):
                    return (86 if temp_blocks_end else 56), 0
            if cmd == "equip" and len(args) == 2 and args[0] in inventory and args[1] in deployed:
                ident = inventory[args[0]]["id"]
                utility = _gear_value(gear.get(ident), profiles[args[1]])
                if utility > 0:
                    return 82, utility + _priority(self.config.equipment, ident)
            if cmd == "buy":
                slot = shop["slots"][args[0]]
                if slot["kind"] == "chess":
                    ident = slot["id"]
                    unit = units.get(ident, _UNKNOWN)
                    if funds - unit.price >= reserve:
                        count = copies[ident]
                        if count and unit.merge and count + 1 >= unit.merge:
                            return 80, value(ident)
                        if not full or len(deployed) < 3:
                            return 76 if not ready_to_level else 64, value(ident)
                        gain = value(ident) - lowest
                        if gain >= 0.65:
                            return 64, gain + min(count, 2)
                if slot["kind"] == "item":
                    item = gear.get(slot["id"])
                    best = max((_gear_value(item, p) for p in profiles.values()), default=0)
                    if item and best >= 0.65 and funds - item.price >= reserve:
                        if not any(p["id"] == slot["id"] for p in inventory.values()):
                            return 59, best
            if (cmd == "levelUp" and not boss and ready_to_level and round_no >= economy.level_from_round
                    and funds - shop["upgradePrice"] >= reserve):
                return 68, 0
            if cmd == "refresh" and (not full or ready_to_level):
                if shop["freeRefreshes"]:
                    return 54, 0
                if (funds - self.catalog.refresh_price >= max(2, reserve)
                        and self._paid_refreshes < economy.paid_refreshes_per_round):
                    return 50, 0
            if (cmd == "sell" and temp_blocks_end and hand_full
                    and args[0].startswith("hand/") and args[0] in bench):
                piece = bench[args[0]]
                return 81, -value(piece["id"]) - len(piece["items"]) - (copies[piece["id"]] > 1)
            if cmd == "sell" and args[0] in bench and len(bench) >= 8:
                ident = bench[args[0]]["id"]
                if (not bench[args[0]]["items"] and copies[ident] == 1 and value(ident) < lowest - 0.5):
                    return 55, -value(ident)
            if cmd == "end":
                return 40, 0
            if cmd in ("sell", "destroy") and args[0].startswith("temp/"):
                return 25, 0
            return 0, 0

        selected = max(range(len(acts)), key=lambda i: rank(acts[i]))
        cmd, *args = acts[selected]
        if cmd == "refresh" and not shop["freeRefreshes"]:
            self._paid_refreshes += 1
        if cmd == "move" and args[0] in deployed:
            self._repositions += 1
        return selected
