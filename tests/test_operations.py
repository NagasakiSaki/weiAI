import unittest
from unittest.mock import patch
from weiai.operations import boss_tiles, level_margin
from weiai.solo import paths, paired, public_choices


class OperationsTests(unittest.TestCase):
    def test_boss_geometry(self):
        route = dict(start=[3,10], steps=[dict(t="wait",s=999)])
        wave = dict(routes=[route],spawns=[dict(routeIndex=0, tag="boss"),dict(routeIndex=1)])
        self.assertEqual(boss_tiles(wave), {(10,10):1})
        route["steps"] = [dict(t="patrol",p=[2,9]),dict(t="patrol",p=[2,3])]
        self.assertEqual(set(boss_tiles(wave)), {(10,10)} | {(9,i) for i in range(3,10)})

    def test_horizon(self):
        schedule = (3,5,6,10,12)
        income = [11]*16
        self.assertLess(level_margin(14,5,1,10,income,schedule,False),0)
        self.assertLess(level_margin(10,4,7,6,income,schedule,False),0)
        self.assertGreater(level_margin(10,4,7,8,income,schedule,False),0)
        self.assertGreater(level_margin(10,4,7,8,income,schedule,False),
                           level_margin(10,4,7,8,income,schedule,True))

    def test_no_future_boss_or_rng(self):
        state = dict(match=dict(round=13,seed=37,bossId="normal",hiddenBossId="secret"),
                     players=[dict(bonds={},pool="hidden")])
        self.assertEqual(set(public_choices(state)["match"]), {"round","bondChoice"})
        state["match"]["round"] = 14
        self.assertEqual(public_choices(state)["match"]["bossId"],"normal")
        self.assertNotIn("secret", str(public_choices(state)))

    @unittest.skipUnless(paths()[0].exists() and paths()[1].exists(),"pinned engine required")
    @patch.dict("os.environ", {"SIMCORE_SOLO_SCALE": "shipped"})
    def test_boss_damage_v022(self):
        old,new = paired([40],workers=1,desktop=True,line="hammer")
        self.assertEqual(old["policy"],"roster")
        self.assertEqual(new["mode"], "mode_single_13")
        self.assertTrue(new["result"]["victory"])
        final = next(w for w in new["rounds"] if w["round"]==14)
        self.assertEqual(final["boss"], "boss_4")
        self.assertEqual(final["pool"]["maxHp"], 2359800)
        self.assertEqual(final["pool"]["hp"], 0)
        self.assertAlmostEqual(final["stats"]["bossDamage"],2359800,places=4)
        self.assertAlmostEqual(final["control"]["damage"],2359800,places=4)
        self.assertEqual(final["control"]["policy"],"roster")
        self.assertTrue(final["operation"]["target"])
