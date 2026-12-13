"""Replay the baseline and shortlisted plans against identical controlled waves."""
from dataclasses import dataclass
from pathlib import Path
import json
import shutil
import subprocess
import sys

from simulator import ProtocolSimulator
from simulator.runtime import DEFAULT_BINARY, DEFAULT_DATA, GAME_VERSION
from .packs import Pack, TABLES, load_pack
from .planner import Plan, Position


def make_spec(pack: Pack, pos: Position, plan: Plan, seed: int):
    lane = pack.lanes[pos.lane]
    enemy = pack.enemies[pos.enemy]
    start, end = lane.path[0], lane.path[-1]
    units = []
    for key, place in plan.places.items():
        row, col = place.tile
        units.append(dict(uid=len(units) + 1, kind="chess", chessId=key, row=row, col=col,
                          dir=place.direction, items=plan.items.get(key, ())))
    return dict(
        kind="normal", version=pack.version, seed=seed, stageId=lane.stage, timeLimit=60,
        rect=dict(r0=9, r1=12, c0=2, c1=10),
        players=[dict(playerId="p0", seat=0, side="L", units=units, bonds=plan.bonds)],
        spawns=[dict(enemyKey=pos.enemy, time=1, count=pos.wave_size, interval=2, countInTotal=True,
                     route=dict(start=dict(row=start[0], col=start[1]), end=dict(row=end[0], col=end[1]),
                                motion="FLY" if enemy.flying else "WALK"))])


@dataclass(frozen=True)
class Result:
    index: int
    seed: int
    engine: str
    killed: int
    leaks: int
    damage: float
    seconds: float
    reason: str
    deaths: int
    total: int

    @property
    def cleared(self):
        return self.reason == "cleared" and self.leaks == 0 and self.killed >= self.total > 0


def js_command(pack):
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).parent / "engine"
        node = str(root / "node.exe")
    else:
        root = Path(__file__).resolve().parents[1] / ".upstreams/Stronghold-Protocol"
        node = shutil.which("node")
    if not node or not (root / "server/sim/Battle.js").is_file():
        raise ValueError("缺少 Node.js 或 Stronghold-Protocol 战斗模块")
    missing = [name for name in TABLES if not (pack.folder / f"{name}.json").is_file()]
    if missing:
        raise ValueError("缺少战斗数据表：" + "、".join(missing))
    return [node, str(Path(__file__).with_name("battle.mjs")), str(pack.folder.resolve()), json.dumps(TABLES)], root


def run_js(pack, specs):
    command, root = js_command(pack)
    request = dict(specs=specs)
    proc = subprocess.run(command, cwd=root,
                          input=json.dumps(request), encoding="utf-8", capture_output=True, timeout=60,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode:
        raise ValueError(proc.stderr[-1200:])
    return json.loads(proc.stdout)


def rust_paths(pack, pos):
    binary, data = DEFAULT_BINARY, DEFAULT_DATA
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).parent / "engine"
        binary, data = root / "simcore.exe", root / "rust-data"
    if pack.version != GAME_VERSION:
        raise ValueError("Rust 对照仅支持第三期下半")
    # The two upstream releases differ in metadata. Verify battle inputs, not just the version label.
    if not binary.is_file() or not data.is_dir():
        raise ValueError("未安装可选的 Rust 模拟器及配套数据")
    for table in ("chess", "items", "bonds", "stages", "enemies"):
        current = json.loads((pack.folder / f"{table}.json").read_bytes())
        pinned = json.loads((data / "season" / f"{table}.json").read_bytes())
        if table == "enemies":
            current, pinned = current[pos.enemy]["stats"], pinned[pos.enemy]["stats"]
        if current != pinned:
            raise ValueError(f"与 Rust 固定数据不匹配：{table}")
    return binary, data


def run_rust(pack, pos, specs):
    binary, data = rust_paths(pack, pos)
    with ProtocolSimulator(binary=binary, data=data) as sim:
        return [sim.battle(spec)["result"] for spec in specs]


def validate_pack(pack, pos):
    pos.validate(pack)
    if not pos.lane or not pack.folder:
        raise ValueError("请先选择地图路线")
    if load_pack(pack.folder).digest != pack.digest:
        raise ValueError("数据已变化，请重新载入版本")


def verify(pack, pos, plans, seeds=(1, 7, 19), rust=False):
    validate_pack(pack, pos)
    baseline = next(plan for plan in plans if not plan.buy)
    candidates = [(0, baseline)] + [(i, p) for i, p in enumerate(plans[:3], 1) if p.buy]
    jobs = [(index, seed, make_spec(pack, pos, plan, seed)) for index, plan in candidates for seed in seeds]
    specs = [spec for _, _, spec in jobs]
    records = run_rust(pack, pos, specs) if rust else run_js(pack, specs)
    return parse_results(pos, jobs, records, "Rust" if rust else "JS")


def parse_results(pos, jobs, records, engine):
    output = []
    for (index, seed, _), result in zip(jobs, records, strict=True):
        if result.get("errors") or result.get("unspawned") or result["total"] < pos.wave_size:
            raise ValueError("模拟异常或敌人未全部出场")
        player = result["perPlayer"]["p0"]
        output.append(Result(index, seed, engine, result["killed"], len(player["leaked"]),
                             player["damageDealt"], result["time"], result["reason"], player["deaths"],
                             result["total"]))
    return output
