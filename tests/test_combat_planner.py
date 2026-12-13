"""Cross-version, isolated regression cases for M3/M4."""
from dataclasses import replace
import json
import unittest

from weiai.battle import Result, make_spec
from weiai.combat import bond_snapshot, skill_uptime
from weiai.packs import Bond, Enemy, Gear, Lane, Pack, Skill, Unit
from weiai.planner import Position, solve


class CombatPlannerTests(unittest.TestCase):
    def setUp(self):
        unit = Unit("Test", "ANY", 1, 2, ("yanShip",), "phys", 100, 1, 1, 1000, 20, True,
                    reach=((0, 0), (0, 1), (0, 2)))
        bond = Bond("Team", (2,), "", {"atk_base": .2, "atk_per_stack": .01}, True)
        lane = Lane("new_map", "Test", ((12, 4), (11, 4), (10, 4)), ((10, 4), (10, 5)), ())
        gear = Gear("Test", {"atk": .25}, "")
        self.pack = Pack("new", "digest", 2, 2, {"a": unit, "b": replace(unit, name="Other")},
                         {"e": Enemy("Enemy", 0, 0, False)}, {"yanShip": bond},
                         {"hammer": gear, "blade": gear}, {"road": lane}, 1, legacy_digest="old")
        self.pos = Position("e", 2, ("a",), ("b",))

    def test_duration_and_initial_sp_change_dps(self):
        skill = Skill("Burst", "INCREASE_WITH_TIME", 10, 10, 10, {"atk": 1}, "")
        unit = replace(self.pack.units["a"], skill=skill)
        self.assertEqual(skill_uptime(unit), .5)
        pack = replace(self.pack, units={"a": unit})
        plan = solve(pack, replace(self.pos, shop=()))[0]
        self.assertEqual(plan.metrics.damage, 150)
        self.assertEqual(skill_uptime(replace(unit, skill=replace(skill, cost=99, initial=0))), 0)

    def test_equipment_assignment_respects_slot_capacity(self):
        plan = solve(self.pack, replace(self.pos, equipment=("blade", "hammer")))[0]
        self.assertEqual(len(plan.items), 2)
        self.assertEqual(plan.metrics.damage, 290)
        self.assertEqual(set(sum(plan.items.values(), ())), {"blade", "hammer"})

    def test_version_effect_and_layer_count(self):
        pos = replace(self.pos, layers=(("yanShip", 10),))
        self.assertEqual(solve(self.pack, pos)[0].metrics.damage, 260)
        old = Bond("Team", (2,), "", {"base_atk": .5}, True)
        self.assertEqual(solve(replace(self.pack, bonds={"yanShip": old}), pos)[0].metrics.damage, 300)
        self.assertEqual(solve(self.pack, pos)[-1].metrics.damage, 100)

    def test_owned_and_downward_bonds(self):
        bond = Bond("Solo", (1,), "", counts_hand=True, maximum=1)
        pack = replace(self.pack, bonds={"yanShip": bond})
        self.assertTrue(bond_snapshot(pack, ("a",), (), {})["yanShip"]["active"])
        self.assertFalse(bond_snapshot(pack, ("a",), ("b",), {})["yanShip"]["active"])

    def test_route_orientation_and_spec_roundtrip(self):
        pos = replace(self.pos, lane="road", equipment=("hammer",), layers=(("yanShip", 8),))
        self.assertEqual(Position.restore(pos.dump(self.pack), [self.pack])[1], pos)
        plan = solve(self.pack, pos)[0]
        self.assertEqual(plan.places["a"].direction, "UP")
        self.assertEqual(plan.places["a"].covered, 3)
        self.assertEqual(len({p.tile for p in plan.places.values()}), 2)
        spec = make_spec(self.pack, pos, plan, 7)
        self.assertEqual(spec["stageId"], "new_map")
        self.assertEqual(spec["spawns"][0]["route"]["start"], {"row": 12, "col": 4})
        self.assertEqual(spec["players"][0]["bonds"]["yanShip"]["layers"], 8)
        self.assertEqual(sum(len(u["items"]) for u in spec["players"][0]["units"]), 1)

    def test_legacy_save_does_not_guess_a_route(self):
        old = dict(schema=1, version="new", digest="old",
                   position=dict(enemy="e", gold=2, field=["a"], shop=["b"]))
        self.assertEqual(Position.restore(json.dumps(old), [self.pack])[1], self.pos)

    def test_no_false_clear_on_timeout_or_leak(self):
        result = Result(0, 1, "JS", 3, 0, 200, 60, "cleared", 0, 3)
        self.assertTrue(result.cleared)
        self.assertFalse(replace(result, reason="timeout").cleared)
        self.assertFalse(replace(result, leaks=1).cleared)
