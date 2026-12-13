"""Deterministic baseline based on visible inventory, board, shop and funds."""
from dataclasses import dataclass
import json
from typing import Any

from environments import PlayerView


@dataclass(frozen=True)
class Economy:
    reserve: int = 2
    level_from_round: int = 2
    min_deployed_to_save: int = 2
    paid_refreshes_per_round: int = 0

    def __post_init__(self) -> None:
        if any(type(value) is not int or value < 0 for value in (
            self.reserve, self.level_from_round, self.min_deployed_to_save,
            self.paid_refreshes_per_round,
        )):
            raise ValueError("economy parameters must be nonnegative integers")


@dataclass(frozen=True)
class HeuristicConfig:
    lineup: tuple[str, ...] = ()
    bands: tuple[str, ...] = ()
    equipment: tuple[str, ...] = ()
    economy: Economy = Economy()

    def __post_init__(self) -> None:
        for ids in (self.lineup, self.bands, self.equipment):
            if (not isinstance(ids, tuple) or any(not isinstance(i, str) or not i for i in ids)
                    or len(ids) != len(set(ids))):
                raise ValueError("preferences must be tuples of unique, nonempty IDs")


def _priority(ids: tuple[str, ...], piece_id: str) -> int:
    return len(ids) - ids.index(piece_id) if piece_id in ids else 0


class HeuristicAgent:
    def __init__(self, config: HeuristicConfig = HeuristicConfig()) -> None:
        self.config = config
        self.reset(0)

    def reset(self, seed: int) -> None:
        self._round: int | None = None
        self._paid_refreshes = 0

    def act(self, view: PlayerView) -> int:
        state = view.state
        if state["round"] != self._round:
            self._round = state["round"]
            self._paid_refreshes = 0
        actions = [json.loads(label) for label in view.actions]
        inventory = {
            f"{area}/{i}": piece
            for area in ("hand", "temp") for i, piece in enumerate(state[area]) if piece
        }
        board = {f"board/{pos}": p for pos, p in state["board"].items() if p}
        deployed = sum(piece["kind"] == "chess" for piece in board.values())
        economy = self.config.economy
        floor = economy.reserve if deployed >= economy.min_deployed_to_save else 0
        shop = state["shop"]

        def rank(action: list[Any]) -> tuple[int, ...]:
            cmd, *args = action
            if cmd == "pickBand":
                return 100, _priority(self.config.bands, args[0])
            if cmd in ("infoReady", "skipBand", "pickBondGroup", "pickCard",
                       "pickReward", "pickDiy", "pickCommand", "pickPersonalChoice"):
                return 90, -len(args[0]) if cmd == "pickDiy" else 0
            if cmd == "move" and args[0] in inventory:
                piece, target = inventory[args[0]], args[1]
                if piece["kind"] == "chess" and target["area"] == "board":
                    pos = f'board/{target["row"]},{target["col"]}'
                    if pos not in board:
                        return (80, _priority(self.config.lineup, piece["id"]),
                                -abs(target["row"] - 11) - abs(target["col"] - 7),
                                int(args[-1] == "RIGHT"))
                if args[0].startswith("temp/") and target["area"] == "hand":
                    if state["hand"][target["idx"]] is None:
                        return 70,
            if cmd == "equip" and len(args) == 2 and args[0] in inventory and args[1] in board:
                item, unit = inventory[args[0]], board[args[1]]
                return 75, _priority(self.config.equipment, item["id"]), _priority(self.config.lineup, unit["id"])
            if (cmd == "levelUp" and deployed and state["round"] >= economy.level_from_round
                    and state["funds"] - shop["upgradePrice"] >= floor):
                return 60,
            if cmd == "buy" and state["funds"] >= floor:
                slot = shop["slots"][args[0]]
                if slot["kind"] == "chess":
                    copies = sum(p["id"] == slot["id"] for p in (*board.values(), *inventory.values()))
                    return 65 if deployed < economy.min_deployed_to_save else 50, _priority(self.config.lineup, slot["id"]), copies
                priority = _priority(self.config.equipment, slot["id"])
                if slot["kind"] == "item" and priority:
                    return 50, priority
            if cmd == "refresh":
                if shop["freeRefreshes"] > 0:
                    return 45,
                if state["funds"] > floor and self._paid_refreshes < economy.paid_refreshes_per_round:
                    return 40,
            if cmd == "end":
                return 30,
            if cmd in ("sell", "destroy") and args[0].startswith("temp/"):
                return 20,
            return 0,

        selected = max(range(len(actions)), key=lambda i: rank(actions[i]))
        if actions[selected][0] == "refresh" and not shop["freeRefreshes"]:
            self._paid_refreshes += 1
        return selected
