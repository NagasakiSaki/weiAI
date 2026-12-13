"""Translate Stronghold-Protocol data directories to the planner's small domain model."""
from dataclasses import dataclass, field
from hashlib import sha256
import json
from pathlib import Path
import sys

Tile = tuple[int, int]


@dataclass(frozen=True)
class Skill:
    name: str
    trigger: str
    duration: float
    cost: float
    initial: float
    params: dict
    description: str


@dataclass(frozen=True)
class Gear:
    name: str
    params: dict
    description: str


@dataclass(frozen=True)
class Lane:
    stage: str
    name: str
    path: tuple[Tile, ...]
    tiles: tuple[Tile, ...]
    high: tuple[Tile, ...]

    def route(self, flying: bool):
        if not flying:
            return self.path
        (r, c), (y, x) = self.path[0], self.path[-1]
        steps = max(abs(y - r), abs(x - c), 1)
        return tuple((round(r + (y-r)*i/steps), round(c + (x-c)*i/steps)) for i in range(steps + 1))


@dataclass(frozen=True)
class Unit:
    name: str
    role: str
    tier: int
    cost: int
    bonds: tuple[str, ...]
    damage: str
    attack: float
    interval: float
    block: int
    hp: int
    defense: int
    anti_air: bool
    skill: Skill | None = None
    reach: tuple[Tile, ...] = ((0, 0),)
    ranged: bool = False


@dataclass(frozen=True)
class Enemy:
    name: str
    defense: int
    resistance: int
    flying: bool


@dataclass(frozen=True)
class Bond:
    name: str
    thresholds: tuple[int, ...]
    description: str
    params: dict = field(default_factory=dict)
    core: bool = False
    counts_hand: bool = False
    maximum: int | None = None


@dataclass(frozen=True)
class Pack:
    version: str
    digest: str
    capacity: int
    shop_size: int
    units: dict[str, Unit]
    enemies: dict[str, Enemy]
    bonds: dict[str, Bond]
    gear: dict[str, Gear] = field(default_factory=dict)
    lanes: dict[str, Lane] = field(default_factory=dict)
    equip_limit: int = 2
    folder: Path | None = None
    legacy_digest: str = ""

    @property
    def label(self):
        return LABELS.get(self.version, self.version)


LABELS = {
    "act1autochess@V1_1": "盟约 · 一期上半",
    "act1autochess": "盟约 · 一期下半",
    "act2autochess@V2_1": "盟约 · 二期上半",
    "act2autochess": "盟约 · 二期下半",
    "act3autochess@V3_1": "规程 · 三期上半",
    "act3autochess@V3_1_1": "规程 · 三期下半",
}
LEGACY_TABLES = ("config", "chess", "bonds", "enemies")
TABLES = LEGACY_TABLES + ("items", "stages", "tokens", "garrisons", "bands", "effects",
                          "choices", "factions", "waves", "bosses", "backups")


def lanes_from(stages, capacity):
    lanes = {}
    for key, stage in stages.items():
        if not stage.get("active"):
            continue
        tiles = stage["deployTiles"]["normal"]
        ground = tuple(map(tuple, tiles["melee"]))
        high = tuple(map(tuple, tiles.get("rangedOnly", [])))
        if len(set(ground)) < capacity:
            continue
        for route, points in stage["groundPaths"].items():
            # Regular single-board field, as defined by the upstream normal rect.
            if not points or not all(9 <= r <= 12 and 2 <= c <= 10 for r, c in points):
                continue
            path = tuple(map(tuple, points))
            name = f"{stage['name']} · {route}"
            lanes[f"{key}/{route}"] = Lane(key, name, path, ground, high)
    return lanes


def gear_from(items):
    result = {}
    for key, row in items.items():
        params = row.get("params") or {}
        if (row.get("itemType") != "EQUIP" or row.get("kind") != "passive"
                or row.get("requiresBondId") or row.get("canGiveBond")):
            continue
        if not params.keys() & {"atk", "def", "max_hp", "attack_speed", "block_cnt"}:
            continue
        name = row["name"] + ("（进阶）" if row.get("isGolden") else "")
        result[key] = Gear(name, params, row.get("desc", ""))
    return result


def default_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent / "packs"
    upstream = Path(__file__).resolve().parents[1] / ".upstreams"
    data = upstream / "Stronghold-Protocol/data"
    from simulator.runtime import DEFAULT_DATA
    return data if data.exists() else DEFAULT_DATA / "season"


def load_pack(folder: Path) -> Pack:
    digest = sha256()
    tables = {}
    for name in TABLES:
        if name not in LEGACY_TABLES and not (folder / f"{name}.json").exists():
            continue
        raw = (folder / f"{name}.json").read_bytes()
        if name not in LEGACY_TABLES:
            digest.update(name.encode())
        digest.update(sha256(raw).digest())
        if name == LEGACY_TABLES[-1]:
            legacy_digest = digest.hexdigest()
        if name not in (*LEGACY_TABLES, "items", "stages"):
            continue
        rows = json.loads(raw)
        if not isinstance(rows, dict):
            raise ValueError(f"{name} 必须为对象")
        tables[name] = rows
    config = tables["config"]
    version = config.get("version", {}).get("id")
    # The original second-season root predates config.version.
    if not version and config.get("season") == "act2autochess":
        version = "act2autochess"
    if not isinstance(version, str) or not version.strip():
        raise ValueError("缺少 version.id")
    economy = config["economy"]
    cap, size = economy["deployCap"], economy["storeCntMax"]
    if any(type(n) is not int or n < 1 for n in (cap, size)) or cap + size > 18:
        raise ValueError("当前穷举器支持 1–18 个场上与商店位置（合计）")

    bonds = {}
    for key, row in tables["bonds"].items():
        supported = (row["countMode"] in ("BOARD", "BOARD_AND_DECK")
                     and row["thresholdTemplate"] in ("count_threshold_upward", "count_threshold_downward")
                     and not row.get("countsGoldenOnly"))
        levels = tuple(sorted(set(row["thresholds"]))) if supported else ()
        if any(type(n) is not int or n < 1 for n in levels):
            raise ValueError(f"盟约阈值错误 {key}")
        maximum = None
        if levels and row.get("thresholdTemplate") == "count_threshold_downward":
            maximum = row.get("maxCount") or levels[0]
        bonds[key] = Bond(row["name"], levels, row.get("desc", ""), row.get("bb") or {},
                          bool(row.get("isCore")), row["countMode"] == "BOARD_AND_DECK", maximum)
    units = {}
    for key, row in tables["chess"].items():
        if not row["visible"] or row["isGolden"]:
            continue
        stats = row["stats"]
        if set(row["bonds"]) - bonds.keys():
            raise ValueError(f"干员引用未知盟约 {key}")
        if row["dmgType"] not in ("phys", "arts", "heal", "true"):
            raise ValueError(f"尚未支持伤害类型 {row['dmgType']}")
        if stats.get("deployLimit", 1) != 1 or stats["bat"] <= 0 or row["price"] < 0:
            raise ValueError(f"部署、价格或攻击间隔异常 {key}")
        raw_skill = row.get("skill")
        skill = None
        if raw_skill:
            skill = Skill(raw_skill["name"], raw_skill.get("spType", ""), raw_skill.get("duration") or 0,
                          raw_skill.get("spCost") or 0, raw_skill.get("initSp") or 0,
                          raw_skill.get("bb") or {}, raw_skill.get("desc", ""))
        units[key] = Unit(row["name"], row["profession"], row["tier"], row["price"],
                          tuple(row["bonds"]), row["dmgType"], stats["atk"],
                          stats["bat"] * 100 / max(1, stats.get("aspd", 100)),
                          stats["blockCnt"], stats["maxHp"], stats["def"], row["canHitFly"], skill,
                          tuple(map(tuple, row.get("rangeGrid") or [[0, 0]])), row.get("position") == "RANGED")
    enemies = {}
    for key, row in tables["enemies"].items():
        stats = row.get("stats")
        if stats and stats.get("motion") in ("WALK", "FLY"):
            enemies[key] = Enemy(row["name"], stats["def"], stats["res"], stats["motion"] == "FLY")
    if not units or not enemies:
        raise ValueError("没有可用的干员或敌人")
    return Pack(version, digest.hexdigest(), cap, size, units, enemies, bonds,
                gear_from(tables.get("items", {})), lanes_from(tables.get("stages", {}), cap),
                economy.get("equipPerChess", 2), folder.resolve(), legacy_digest)


def discover(root: Path):
    folders = [root] if (root / "config.json").is_file() else []
    folders.extend(sorted((root / "versions").glob("*/config.json")))
    packs, errors = {}, []
    for entry in folders:
        folder = entry if entry == root else entry.parent
        try:
            pack = load_pack(folder)
            if pack.version in packs:
                raise ValueError(f"重复版本 {pack.version}")
            packs[pack.version] = pack
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            errors.append(f"{folder.name} · {exc}")
    if not packs and not errors:
        errors.append(f"未找到数据包 {root}")
    order = list(LABELS)
    return sorted(packs.values(), key=lambda p: order.index(p.version) if p.version in order else len(order),
                  reverse=True), errors
