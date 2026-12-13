"""Transparent static combat estimates. The external battle engines resolve event timing."""
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

from .packs import Enemy, Lane, Pack, Tile, Unit


@dataclass(frozen=True)
class Placement:
    tile: Tile
    direction: str
    covered: int
    factor: float


@dataclass(frozen=True)
class Contribution:
    damage: float
    healing: float
    defense: float


def skill_uptime(unit: Unit, horizon=60.0):
    """Fraction of the test window active. Instant casts count as one attack interval."""
    skill = unit.skill
    if not skill:
        return 0.
    duration = skill.duration if skill.duration > 0 else skill.params.get("duration", unit.interval)
    if skill.trigger == "ON_DEPLOY":
        return min(1., max(0., duration / horizon))
    seconds_per_sp = {"INCREASE_WITH_TIME": 1., "INCREASE_WHEN_ATTACK": unit.interval,
                      "INCREASE_WHEN_TAKEN_DAMAGE": 2.}.get(skill.trigger)
    if not seconds_per_sp or skill.cost <= 0 or duration <= 0:
        return 0.
    first = max(0., skill.cost - skill.initial) * seconds_per_sp
    cycles, remainder = divmod(max(0., horizon - first), skill.cost * seconds_per_sp + duration)
    return (cycles * duration + min(duration, remainder)) / horizon


def bond_snapshot(pack: Pack, lineup, bench, layers):
    counts = Counter(b for key in lineup for b in pack.units[key].bonds)
    counts.update(b for key in bench for b in pack.units[key].bonds if pack.bonds[b].counts_hand)
    harmony = counts["maniShip"] > 0
    snapshot = {}
    for key, n in counts.items():
        bond = pack.bonds[key]
        n += int(harmony and bond.core)
        tier = sum(n >= t for t in bond.thresholds)
        if bond.maximum is not None and n > bond.maximum:
            tier = 0
        snapshot[key] = dict(count=n, tier=tier, active=tier > 0, layers=layers.get(key, 0))
    return snapshot


def bond_modifiers(pack, key, active, layers, equipped):
    """Effect handlers are scoped by mechanic ID. Coefficients come from this pack."""
    u = pack.units[key]
    atk = hp = defense = speed = bonus_arts = 0.
    scale = 1.
    for ident, tier in active:
        bond = pack.bonds[ident]
        bb = bond.params
        stacks = layers.get(ident, 0)

        def value(name):
            base = bb.get("base_" + name, bb.get(name + "_base", 0))
            return base + stacks * bb.get(name + "_per_stack", 0)

        member = ident in u.bonds or (bond.core and "maniShip" in u.bonds)
        if ident == "steadShip":
            hp += value("max_hp")
        elif ident == "deputShip":
            defense += value("def")
        elif ident == "preciShip" and (member or tier >= 2 and u.ranged):
            atk += value("atk")
        elif not member:
            continue
        elif ident in ("yanShip", "lethaniaShip", "ursusShip"):
            atk += value("atk")
            hp += value("hp")
        elif ident == "egirShip":
            hp += value("max_hp")
        elif ident == "soloShip":
            atk += bb.get("atk", 0)
            hp += bb.get("max_hp", 0)
        elif ident == "skillfulShip":
            speed += value("attack_speed")
        elif ident == "siracusaShip":
            speed += value("attack_speed") * min(1., value("duration") / 60)
        elif ident == "victoriaShip" and equipped:
            scale *= value("damage_scale") or 1
        elif ident == "arcaneShip":
            if "atk_base" in bb:
                bonus_arts += value("atk")
            elif u.damage == "arts":
                scale *= value("damage_scale") or 1
    return atk, hp, defense, speed, scale, bonus_arts


def contribution(pack, key, enemy, active, layers, items):
    u = pack.units[key]
    atk, hp, defense, speed, scale, arts = bond_modifiers(pack, key, active, layers, bool(items))
    block = u.block
    for item in items:
        params = pack.gear[item].params
        atk += params.get("atk", 0)
        hp += params.get("max_hp", 0)
        defense += params.get("def", 0)
        speed += params.get("attack_speed", 0)
        block += params.get("block_cnt", 0)
    uptime = skill_uptime(u)
    bb = u.skill.params if u.skill else {}
    dps = healing = tank = 0.
    for casting, fraction in ((False, 1 - uptime), (True, uptime)):
        params = bb if casting else {}
        power = u.attack * max(0, 1 + atk + params.get("atk", 0))
        frequency = max(0.1, 1 + (speed + params.get("attack_speed", 0)) / 100) / u.interval
        if u.damage == "heal":
            healing += power * params.get("heal_scale", 1) * frequency * fraction
        elif not enemy.flying or u.anti_air:
            hit = power * params.get("atk_scale", 1)
            arts_multiplier = max(0.05, 1 - enemy.resistance / 100)
            if u.damage == "phys":
                hit = max(hit * 0.05, hit - enemy.defense)
            elif u.damage == "arts":
                hit *= arts_multiplier
            dps += (hit + power * arts * arts_multiplier) * scale * frequency * fraction
        if block >= 2 and not enemy.flying:
            life = u.hp * (1 + hp + params.get("max_hp", 0))
            armor = u.defense * (1 + defense + params.get("def", 0))
            tank += (life + 3 * armor) / 3000 * fraction
    return Contribution(dps, healing, tank)


@lru_cache(maxsize=512)
def rotations(reach):
    return {"RIGHT": reach, "UP": tuple((c, -r) for r, c in reach),
            "LEFT": tuple((-r, -c) for r, c in reach), "DOWN": tuple((-c, r) for r, c in reach)}


def options(unit: Unit, lane: Lane, enemy: Enemy):
    path = lane.route(enemy.flying)
    choices = []
    for r, c in lane.tiles + (lane.high if unit.ranged else ()):
        for direction, reach in rotations(unit.reach).items():
            cells = {(r + dr, c + dc) for dr, dc in reach}
            covered = sum(tile in cells for tile in path)
            can_block = not enemy.flying and unit.block > 0 and (r, c) in path
            factor = min(1., covered / len(path) + (0.35 if can_block else 0))
            choices.append(Placement((r, c), direction, covered, factor))
    return sorted(choices, key=lambda point: (-point.factor, -point.covered))


def deploy(pack, lineup, choices):
    """Reserve legal tiles for melee first, then maximize heal coverage of allies."""
    taken = set()
    places = {}
    for key in sorted(lineup, key=lambda k: (pack.units[k].damage == "heal", pack.units[k].ranged,
                                             -pack.units[k].block, k)):
        u = pack.units[key]
        available = (point for point in choices[key] if point.tile not in taken)
        if u.damage == "heal":
            def coverage(point):
                r, c = point.tile
                return sum((r + dr, c + dc) in taken for dr, dc in rotations(u.reach)[point.direction])
            place = max(available, key=coverage, default=None)
        else:
            place = next(available, None)
        if place is None:
            raise ValueError("当前地图没有足够的合法部署格")
        places[key] = place
        taken.add(place.tile)
    return places
