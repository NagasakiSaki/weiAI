"""Read static card data from the pinned season, without consulting a match."""
from dataclasses import dataclass
import json
from pathlib import Path
from types import MappingProxyType
from typing import Mapping


@dataclass(frozen=True)
class Unit:
    tier: int = 1
    price: int = 2
    golden: bool = False
    merge: int = 0
    role: str = ""
    damage: str = ""
    airborne: bool = False
    block: int = 0
    dps: float = 0
    endurance: float = 0
    ranges: tuple[tuple[int, int], ...] = ((0, 0),)


@dataclass(frozen=True)
class Gear:
    price: int
    wearable: bool
    attack: float
    defense: float
    block: float


@dataclass(frozen=True)
class SeasonCatalog:
    units: Mapping[str, Unit]
    gear: Mapping[str, Gear]
    starting_life: Mapping[str, int]
    boss_rounds: Mapping[str, int]
    refresh_price: int
    deploy_cap: int
    carryover_bands: frozenset[str]

    @classmethod
    def load(cls, data: Path) -> "SeasonCatalog":
        def table(key: str) -> dict:
            return json.loads((data / "season" / f"{key}.json").read_bytes())

        units = {}
        for ident, row in table("chess").items():
            stats = row.get("stats") or {}
            if not stats or row.get("tier") is None:
                continue
            units[ident] = Unit(
                int(row["tier"]), int(row.get("price") or 0), bool(row.get("isGolden")),
                int(row.get("upgradeNum") or 0), row.get("profession") or "",
                row.get("dmgType") or "", bool(row.get("canHitFly")), int(stats.get("blockCnt") or 0),
                (stats.get("atk") or 0) / max(0.35, stats.get("bat") or 1),
                (stats.get("maxHp") or 0) + 3 * (stats.get("def") or 0),
                tuple(map(tuple, row.get("rangeGrid") or ((0, 0),))),
            )
        equipment = {}
        for ident, row in table("items").items():
            params = row.get("params") or {}
            equipment[ident] = Gear(
                int(row.get("price") or 0),
                row.get("itemType") == "EQUIP" and not (row.get("kind") or "").startswith("consume_on_equip"),
                (params.get("atk") or 0) + (params.get("atk_speed") or 0) / 100,
                (params.get("def") or 0) + (params.get("max_hp") or 0),
                params.get("block_cnt") or 0,
            )
        config = table("config")
        return cls(
            MappingProxyType(units), MappingProxyType(equipment),
            MappingProxyType({key: int(row.get("totalHp") or 0) for key, row in table("bands").items()}),
            MappingProxyType({key: int(row["bossRound"]) for key, row in config["modes"].items()
                              if row.get("bossRound") is not None}),
            int(config["economy"]["refreshPrice"]),
            int(config["economy"]["deployCap"]),
            frozenset(config["economy"]["leftoverFundsKeptByBands"]),
        )
