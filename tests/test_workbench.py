"""Regression coverage for the independent planner, with no game installation."""
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from weiai.packs import Bond, Enemy, Pack, Unit, discover
from weiai.planner import Position, solve


def sample():
    unit = Unit("A", "TANK", 1, 2, ("team",), "phys", 500, 1, 1, 1000, 50, False)
    units = {"a": unit, "b": replace(unit, name="B", damage="arts", anti_air=True, cost=3),
             "c": replace(unit, name="C", attack=50, bonds=())}
    return Pack("s1", "digest", 2, 3, units,
                {"ground": Enemy("Ground", 0, 70, False), "fly": Enemy("Fly", 10, 0, True)},
                {"team": Bond("Team", (2,), "")})


class WorkbenchTests(unittest.TestCase):
    def test_budget_and_enemy_change_optimum(self):
        pack = sample()
        pos = Position("ground", 3, (), ("a", "b"))
        self.assertEqual(solve(pack, pos)[0].buy, ("a",))
        self.assertEqual(solve(pack, replace(pos, enemy="fly"))[0].buy, ("b",))
        self.assertEqual(solve(pack, replace(pos, gold=0))[0].buy, ())

    def test_best_swap_and_threshold_change(self):
        pack = sample()
        pos = Position("ground", 3, ("a", "c"), ("b",))
        plan = solve(pack, pos)[0]
        self.assertEqual(plan.bench, ("c",))
        self.assertEqual(plan.metrics.levels, {"team": 1})
        changed = replace(pack, bonds={"team": Bond("Team", (3,), "")})
        self.assertEqual(solve(changed, pos)[0].metrics.levels, {"team": 0})

    def test_version_and_content_are_both_required(self):
        pack = sample()
        pos = Position("ground", 3, ("a",), ("b",))
        doc = pos.dump(pack)
        self.assertEqual(Position.restore(doc, [pack]), (pack, pos))
        for other in [replace(pack, version="s2"), replace(pack, digest="changed")]:
            with self.assertRaises(ValueError):
                Position.restore(doc, [other])

    def test_reject_invalid_positions(self):
        for field in [("a", "b", "c"), ("a", "a"), ("unknown",)]:
            with self.assertRaises(ValueError):
                solve(sample(), Position("ground", 1, field, ()))

    def test_future_pack_and_broken_sibling(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            future = root / "versions" / "new"
            future.mkdir(parents=True)
            (root / "config.json").write_text("{", encoding="utf8")
            tables = {
                "config": {"version": {"id": "future"}, "economy": {"deployCap": 4, "storeCntMax": 2}},
                "chess": {"a": {"name": "New", "profession": "NEW", "visible": True, "isGolden": False,
                                "price": 1, "tier": 1, "bonds": ["b"], "canHitFly": False, "dmgType": "phys",
                                "stats": {"bat": 1, "atk": 5, "blockCnt": 1, "maxHp": 10, "def": 2}}},
                "enemies": {"e": {"name": "Foe", "stats": {"motion": "WALK", "def": 5, "res": 0}}},
                "bonds": {"b": {"name": "Special", "countMode": "FUTURE"}},
            }
            for key, table in tables.items():
                (future / f"{key}.json").write_text(json.dumps(table), encoding="utf8")
            packs, errors = discover(root)
            self.assertEqual(len(errors), 1)
            self.assertEqual([p.version for p in packs], ["future"])
            self.assertEqual(packs[0].bonds["b"].thresholds, ())
            self.assertEqual(solve(packs[0], Position("e", 1, (), ("a",)))[0].buy, ("a",))
