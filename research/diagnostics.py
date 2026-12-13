"""Summarize seat-visible decisions and keep failure evidence separate from attribution."""
from collections import Counter
from dataclasses import dataclass, field
import argparse
import json
from pathlib import Path

from agents.catalog import SeasonCatalog
from simulator.runtime import DEFAULT_DATA, verify_core


@dataclass
class SeatAudit:
    catalog: SeasonCatalog
    actions: Counter[str] = field(default_factory=Counter, init=False)
    signals: Counter[str] = field(default_factory=Counter, init=False)
    directions: Counter[str] = field(default_factory=Counter, init=False)
    end_expected_uniform: float = field(default=0.0, init=False)
    last_prep: dict | None = field(default=None, init=False)

    def observe(self, state: dict, menu: tuple[str, ...] | list[str], index: int) -> None:
        action, *args = json.loads(menu[index])
        self.actions[action] += 1
        if '["end"]' in menu:
            self.signals["end_available"] += 1
            self.signals["menu_size_when_end_available"] += len(menu)
            self.end_expected_uniform += 1 / len(menu)
            if action == "move":
                self.signals["moves_when_end_available"] += 1
        if action == "move" and args[1]["area"] == "board":
            self.directions[args[2]] += 1
            if args[0].startswith("board/"):
                position = f'{args[1]["row"]},{args[1]["col"]}'
                self.signals["board_to_board_moves"] += 1
                if position == args[0][6:] and state["board"][position].get("dir") == args[2]:
                    self.signals["same_position_and_direction_moves"] += 1
        if action == "buy":
            slot = state["shop"]["slots"][args[0]]
            self.signals[f'{slot["kind"]}_purchases'] += 1
        if action == "end":
            self._end(state, menu)

    def _end(self, state: dict, menu: tuple[str, ...] | list[str]) -> None:
        units = self.catalog.units
        board = {pos: p for pos, p in state["board"].items() if p and p["kind"] == "chess"}
        reserve = {f"{area}/{pos}": p for area in ("hand", "temp")
                   for pos, p in enumerate(state[area]) if p and p["kind"] == "chess"}
        equipped = sum(sum(item is not None for item in p["items"]) for p in board.values())
        tier = {pos: units[p["id"]].tier for pos, p in board.items() if p["id"] in units}
        reserves = {ref: units[p["id"]].tier for ref, p in reserve.items() if p["id"] in units}
        self.signals["board_units_at_end_sum"] += len(board)
        self.signals["equipped_items_at_end_sum"] += equipped
        self.signals["board_tiers_at_end_sum"] += sum(tier.values())
        self.signals["golden_units_at_end_sum"] += sum(
            units[p["id"]].golden for p in board.values() if p["id"] in units
        )
        if state["bandId"] not in self.catalog.carryover_bands:
            self.signals["noncarryover_funds_at_end_sum"] += state["funds"]
        self.signals["funded_legal_upgrade_at_end"] += '["levelUp"]' in menu
        has_upgrade_swap = has_equip = has_equip_purchase = False
        for label in menu:
            if label.startswith('["move",') and '"area":"board"' in label:
                _, ref, target, _ = json.loads(label)
                dest = f'{target["row"]},{target["col"]}'
                if ref in reserves and dest in tier and reserves[ref] > tier[dest]:
                    has_upgrade_swap = True
            elif label.startswith('["equip",'):
                _, _, target, *swap = json.loads(label)
                if not swap and target[6:] in board and target.startswith("board/"):
                    has_equip = True
            elif label.startswith('["buy",'):
                slot = state["shop"]["slots"][json.loads(label)[1]]
                gear = self.catalog.gear.get(slot["id"])
                if gear and gear.wearable:
                    has_equip_purchase = True
        self.signals["higher_tier_legal_swap_at_end"] += has_upgrade_swap
        self.signals["legal_equipment_at_end"] += has_equip
        self.signals["legal_wearable_purchase_at_end"] += has_equip_purchase
        self.last_prep = {
            "round": state["round"], "life": state["lp"], "funds": state["funds"],
            "shop_level": state["shop"]["level"], "deployed": len(board),
            "equipment": equipped, "board_tier_sum": sum(tier.values()),
            "higher_tier_legal_swap": has_upgrade_swap,
            "lineup": [{"pos": pos, "id": p["id"], "dir": p.get("dir"),
                        "items": [item["id"] for item in p["items"] if item]} for pos, p in board.items()],
        }

    def result(self) -> dict:
        return {"actions": dict(self.actions), "signals": dict(self.signals),
                "deployment_facings": dict(self.directions), "last_prep": self.last_prep,
                "expected_end_choices_under_uniform_menu": self.end_expected_uniform}


def classify(reason: str, hidden_reached: bool | None, hidden_cleared: bool | None,
             sim_errors: int | None) -> dict:
    """Use observed outcomes for classification. Approximate combat is a separate qualifier."""
    category = {
        "step_limit": "decision_budget_exhausted",
        "eliminated": "eliminated_before_boss_settlement",
        "defeat": "main_boss_defeat",
        "error": "engine_error",
    }.get(reason, "other_terminal")
    if reason == "victory":
        category = "main_boss_clear"
        if hidden_reached:
            category = "hidden_boss_clear" if hidden_cleared else "main_clear_hidden_defeat"
    error_evidence = True if reason == "error" else (sim_errors > 0 if sim_errors is not None else None)
    return {"outcome": category, "sim_reported_errors": sim_errors,
            "simulator_error_evidence": error_evidence}


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize existing per-seat trajectory JSONL.")
    parser.add_argument("trajectories", type=Path)
    parser.add_argument("--data", type=Path, default=DEFAULT_DATA)
    args = parser.parse_args()
    verify_core(args.data)
    catalog = SeasonCatalog.load(args.data)
    with args.trajectories.open(encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            audit = SeatAudit(catalog)
            for step in row["decisions"]:
                audit.observe(step["state"], step["actions"], step["action_index"])
            identifiers = {key: row[key] for key in ("run_id", "mode", "policy", "seed", "seat")}
            print(json.dumps({**identifiers, **audit.result()}, allow_nan=False))


if __name__ == "__main__":
    main()
