"""Turn-based PvE environments. Give policies a PlayerView, never the coordinator."""
from __future__ import annotations

from simulator.runtime import SOLO_MODE
import json
from functools import lru_cache
from collections.abc import Callable, Sequence
from copy import copy
from dataclasses import dataclass

from simulator import Observation, ProtocolSimulator, SimulatorError
from simulator.client import Action, JSONObject

ACTION_CAPACITY = 65536


def legal_action_mask(count: int, capacity: int = ACTION_CAPACITY) -> bytes:
    """One byte per index, with a legal prefix and zero padding."""
    if type(count) is not int or type(capacity) is not int or not 0 <= count <= capacity:
        raise ValueError("legal menu does not fit the action space")
    return b"\x01" * count + bytes(capacity - count)


@dataclass(frozen=True, eq=False)
class PlayerView:
    seat: int
    state: JSONObject
    actions: tuple[str, ...]
    done: bool
    victory: bool | None

    def action_mask(self, capacity: int = ACTION_CAPACITY) -> bytes:
        return legal_action_mask(len(self.actions), capacity)


def _fields(row: dict, names: tuple[str, ...]) -> dict:
    # Only scalar values may leave the engine through this selector.
    return {key: row[key] for key in names if key in row and
            (row[key] is None or type(row[key]) in (str, bool, int, float))}


@lru_cache(maxsize=65536)
def _move_board_label(source: str, row: int, col: int, direction: str) -> str:
    return f'["move","{source}",{{"area":"board","col":{col},"row":{row}}},"{direction}"]'


@lru_cache(maxsize=32768)
def _move_label(source, dest, direction):
    return json.dumps(["move", source, dict(dest), direction], separators=(",", ":"), sort_keys=True)


@lru_cache(maxsize=16384)
def _flat_label(items: tuple) -> str:
    return json.dumps(items, separators=(",", ":"), sort_keys=True)


_SIMPLE_LABELS = {
    cmd: f'["{cmd}"]'
    for cmd in ("end", "infoReady", "skipBand", "refresh", "freeze", "levelUp")
}


def _project(snapshot: Observation, seat: int, wearables: frozenset[str],
             economy_actions=False) -> tuple[PlayerView, list[Action]]:
    player = snapshot.state["players"][seat]
    shop = player["shop"]
    own = _fields(player, ("alive", "lp", "funds", "bandId", "ready"))
    own["round"] = snapshot.state["match"]["round"]
    if snapshot.done:
        own["outcome"] = _fields(snapshot.result, ("victory", "roundsPassed", "reason"))
    own["shop"] = {**_fields(shop, ("level", "freeRefreshes", "frozen", "upgradePrice")),
                   "slots": [_fields(s, ("kind", "id", "sold")) if s else None for s in shop["slots"]]}
    refs: dict[int, str] = {}
    wearable_uids = set()

    def piece(row: dict | None, position: str) -> dict | None:
        if not row:
            return None
        refs[row["uid"]] = position
        if row["id"] in wearables:
            wearable_uids.add(row["uid"])
        visible = _fields(row, ("id", "kind", "dir"))
        visible["items"] = [piece(item, f"{position}/item/{i}") for i, item in enumerate(row.get("items", []))]
        return visible

    for area in ("hand", "temp"):
        own[area] = [piece(p, f"{area}/{i}") for i, p in enumerate(player[area])]
    own["board"] = {pos: piece(p, f"board/{pos}") for pos, p in player["board"]}

    menu = {}
    active = snapshot.decision is not None and snapshot.decision.seat == seat
    for raw in snapshot.legal if active else ():
        cmd, *args = raw
        simple = _SIMPLE_LABELS.get(cmd)
        if simple is not None:
            menu[simple] = raw
            continue
        if cmd in ("buy", "pickReward", "pickBand", "pickCard", "pickBondGroup", "pickDiy"):
            try:
                menu[_flat_label(tuple(raw))] = raw
                continue
            except TypeError:
                label = raw
        elif cmd in ("pickCommand", "pickPersonalChoice"):
            label = [cmd, args[1] if cmd == "pickCommand" else args[0]]
        elif cmd in ("sell", "destroy", "unequip") and args[0] in refs:
            menu[_flat_label((cmd, refs[args[0]]))] = raw
            continue
        elif cmd == "move" and args[0] in refs:
            dest_raw = args[1]
            if len(args) == 3 and isinstance(args[2], str) and dest_raw.get("area") == "board":
                r = dest_raw.get("row")
                c = dest_raw.get("col")
                idx = dest_raw.get("idx")
                if idx is None and type(r) is int and type(c) is int and args[2] in ("UP", "DOWN", "LEFT", "RIGHT"):
                    menu[_move_board_label(refs[args[0]], r, c, args[2])] = raw
                    continue
                dest = tuple(_fields(dest_raw, ("area", "row", "col", "idx")).items())
                menu[_move_label(refs[args[0]], dest, args[2])] = raw
                continue
            label = [cmd, refs[args[0]], _fields(dest_raw, ("area", "row", "col", "idx")), *args[2:]]
        elif (cmd == "useCommand" and economy_actions and player["bandId"] == "band_prepfin"
              and args[1].get("uid") in refs):
            label = ["repeatTrait", refs[args[1]["uid"]]]
        elif (cmd == "equip" and economy_actions and len(args) == 2 and args[0] not in wearable_uids
              and all(uid in refs for uid in args)):
            menu[_flat_label(("useItem", refs[args[0]], refs[args[1]]))] = raw
            continue
        elif cmd == "equip" and args[0] in wearable_uids and all(uid in refs for uid in args):
            menu[_flat_label((cmd, *(refs[uid] for uid in args)))] = raw
            continue
        else:
            continue
        menu[json.dumps(label, separators=(",", ":"), sort_keys=True)] = raw
    labels = tuple(sorted(menu))
    if active and not labels:
        raise SimulatorError("decision has no supported seat-visible action")
    win = snapshot.result["victory"] if snapshot.done else None
    return PlayerView(seat, own, labels, snapshot.done, win), [menu[label] for label in labels]


class MatchEnv:
    """One match on a caller-owned process. A successful reset invalidates its old forks."""
    def __init__(self, sim: ProtocolSimulator, mode: str | int, seats: int) -> None:
        self._sim = sim
        self._mode = mode
        self._seats = seats
        items = json.loads((sim.data / "season" / "items.json").read_bytes())
        self._wearables = frozenset(k for k, item in items.items() if item.get("itemType") == "EQUIP"
                                    and not str(item.get("kind")).startswith("consume_on_equip"))
        self._snapshot: Observation | None = None
        self._issued: dict[int, tuple[PlayerView, list[Action]]] = {}
        self.economy_actions = False

    def _set(self, snapshot: Observation | None) -> None:
        self._snapshot = snapshot
        self._issued = {}

    def _current(self) -> Observation:
        if self._snapshot is None or not self._sim.has_session(self._snapshot.session):
            raise SimulatorError("reset an active environment first")
        return self._snapshot

    def reset(self, seed: int) -> None:
        self._set(self._sim.reset(self._mode, seed, self._seats))

    @property
    def current_player(self) -> int | None:
        decision = self._current().decision
        return decision.seat if decision else None

    @property
    def configured_mode(self) -> str | int:
        return self._mode

    def observe(self, player: int) -> PlayerView:
        current = self._current()
        if type(player) is not int or not 0 <= player < self._seats:
            raise ValueError("invalid player")
        if player not in self._issued:
            self._issued[player] = _project(current, player, self._wearables, self.economy_actions)
        return self._issued[player][0]

    def legal_actions(self, player: int) -> tuple[str, ...]:
        return self.observe(player).actions

    def terminal_metrics(self) -> JSONObject:
        """Pass selected terminal counters to the trusted evaluation coordinator."""
        snapshot = self._current()
        if snapshot.result is None:
            raise SimulatorError("terminal metrics require a completed match")
        result = _fields(snapshot.result, ("victory", "roundsPassed", "reason", "teamLp",
                                          "hiddenReached", "hiddenCleared"))
        match = snapshot.state["match"]
        result["simErrors"] = match["simErrors"]
        result["lastBossPool"] = _fields(match["bossPool"] or {}, ("hp", "maxHp"))
        standings = {player["seat"]: player for player in snapshot.result["players"]}
        result["players"] = [
            {**_fields(player, ("seat", "alive", "lp", "funds", "bandId")),
             **_fields(player["stats"], ("gold", "fundsGained", "leaks", "bossDamage")),
             "lineup": [
                 {**_fields(unit, ("id", "row", "col", "golden", "tier")), "items": unit["items"]}
                 for unit in standings[player["seat"]]["lineup"]
             ]}
            for player in snapshot.state["players"]
        ]
        return result

    def step(self, view: PlayerView, index: int) -> bool:
        current = self._current()
        issued = self._issued.get(view.seat)
        if view.seat != self.current_player or issued is None or issued[0] is not view:
            raise SimulatorError("stale view or inactive player")
        if type(index) is not int or not 0 <= index < len(issued[1]):
            raise ValueError("action index outside current menu")
        nxt = self._sim.step(current.session, issued[1][index], decision_id=current.decision.id)
        self._set(nxt)
        return nxt.done

    def probes(self, view, seeds, indices):
        issued = self._issued.get(view.seat)
        if not issued or issued[0] is not view:
            raise SimulatorError("stale trial view")
        return self._sim.probes(self._current().session, seeds, [issued[1][i] for i in indices])

    def clone(self, seed: int | None = None, *, seen=None) -> MatchEnv:
        fork = copy(self)
        fork._set(self._sim.clone(self._current().session, seed, seen=seen))
        return fork

    def drop(self) -> None:
        self._sim.drop(self._current().session)
        self._set(None)


class SoloEnv(MatchEnv):
    def __init__(self, sim: ProtocolSimulator, mode: str = SOLO_MODE) -> None:
        if not isinstance(mode, str) or not mode.startswith("mode_single_"):
            raise ValueError("expected a solo mode")
        super().__init__(sim, mode, 1)


class CoopEnv(MatchEnv):
    def __init__(self, sim: ProtocolSimulator, mode: str | int = 2) -> None:
        if isinstance(mode, str) and not mode.startswith("mode_multi_"):
            raise ValueError("expected a multiplayer mode")
        super().__init__(sim, mode, 4)

    def run_turn(self, policies: Sequence[Callable[[PlayerView], int]]) -> bool:
        """Dispatch one decision. Each policy receives only its own projected value."""
        if len(policies) != 4:
            raise ValueError("expected one policy per seat")
        seat = self.current_player
        if seat is None:
            raise SimulatorError("match has ended")
        view = self.observe(seat)
        return self.step(view, policies[seat](view))
