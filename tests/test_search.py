"""Version-agnostic fixtures, including deliberate disagreement between engines."""
from dataclasses import replace
from random import Random
from unittest import TestCase
from unittest.mock import patch

from weiai.battle import Result
from weiai.combat import options
from weiai.packs import Unit, Enemy, Lane, Pack, Gear
from weiai.planner import Position, solve
from weiai.pool import worker_limit, BattlePool
from weiai.search import neighbors, rank, compare, search, signature


class Fixture:
    def __init__(self):
        u = Unit("X", "role", 1, 1, (), "phys", 10, 1, 1, 100, 0, True,
                 reach=((0, 0), (0, 1)))
        road = ((9, 2), (9, 3), (9, 4))
        lane = Lane("stage", "", road, road, ((10, 3),))
        g = Gear("", {"atk": .2}, "")
        self.pack = Pack("future", "abc", 2, 1, {"x": u, "y": replace(u, ranged=True)},
                         {"e": Enemy("", 0, 0, False)}, {}, {"i": g, "j": g}, {"a": lane}, 1)
        self.pos = Position("e", 2, ("x",), ("y",), "a", ("i", "j"))
        self.plans = solve(self.pack, self.pos)
        self.paths = True
        self.note = ""
        self.calls = []

    def run(self, candidates, seeds, engine="JS"):
        rows = []
        for i, p in candidates:
            self.calls.append((engine, signature(p), tuple(seeds)))
            wins = p.places["x"].direction == "LEFT"
            if engine == "Rust":
                wins = not wins
            for s in seeds:
                rows.append(Result(i, s, engine, 8 if wins else 6, 0 if wins else 2, 10., 20.,
                                   "cleared", 0, 8))
        return rows


class SearchTests(TestCase):
    def test_constraints_and_all_moves(self):
        f = Fixture()
        p = f.plans[0]
        choices = {k: {(x.tile, x.direction): x for x in options(u, f.pack.lanes["a"], f.pack.enemies["e"])}
                   for k, u in f.pack.units.items()}
        variants = list(neighbors(p, choices, f.pos.equipment, 1, Random(0)))
        self.assertTrue(any(v.items != p.items for v in variants))
        self.assertTrue(any(v.places["x"].tile == p.places["y"].tile for v in variants))
        self.assertTrue(any(v.places["x"].direction == "LEFT" for v in variants))
        self.assertTrue(any(v.places["y"].tile == (10, 3) for v in variants))
        for v in variants:
            self.assertNotEqual(v.places["x"].tile, (10, 3))
            self.assertNotEqual(v.places["x"].tile, v.places["y"].tile)
            items = sum(v.items.values(), ())
            self.assertEqual(len(set(items)), len(items))
            self.assertTrue(all(len(g) <= 1 for g in v.items.values()))

    def test_seeded_search_and_no_repeat(self):
        f = Fixture()
        f.paths = False
        result = search(f, f.plans, 60)
        self.assertTrue(all(r.cleared for r in result.after))
        self.assertEqual(result.count, 60)
        self.assertEqual(len(set(f.calls[:60])), 60)
        self.assertEqual(result.plan, search(f, f.plans, 60).plan)
        self.assertEqual(f.plans, solve(f.pack, f.pos))

    def test_reference_degrades_neither_control_nor_timeout(self):
        f = Fixture()
        result = search(f, f.plans, 17)
        self.assertLessEqual(rank(result.after), rank(result.before))
        self.assertGreater(result.calibration["clear_diff"], 0)
        row = result.before[0]
        self.assertGreater(rank([replace(row, reason="timeout", leaks=0)]), rank([row]))
        with self.assertRaises(ValueError):
            compare([row, row], [row])

    def test_fallback_and_empty_field(self):
        f = Fixture()
        f.pos = replace(f.pos, shop=(), field=())
        def fail(cases, seeds, engine="JS"):
            if engine == "Rust":
                raise ValueError("offline")
            return [Result(i, s, engine, 0, 8, 0, 30, "cleared", 0, 8) for i, _ in cases for s in seeds]
        f.run = fail
        result = search(f, solve(f.pack, f.pos))
        self.assertEqual((result.engine, result.count), ("JS", 1))
        self.assertIn("offline", result.note)

    def test_wrong_digest_and_memory_limit(self):
        f = Fixture()
        with patch("weiai.battle.load_pack", return_value=f.pack), self.assertRaisesRegex(ValueError, "变化"):
            BattlePool(replace(f.pack, folder="dummy", digest="mismatch"), f.pos)
        self.assertEqual(worker_limit(2500), 1)
        with patch("os.cpu_count", return_value=16):
            self.assertEqual(worker_limit(8192), 4)
