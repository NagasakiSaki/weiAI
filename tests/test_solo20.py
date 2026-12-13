import itertools
from random import Random
import unittest
from unittest.mock import patch

from weiai.roster import matching, merge_target, purchase_group, MODE
from weiai.solo import paired, summary, capture_wave, paths


class SoloTests(unittest.TestCase):
    def test_matching_beats_greedy_and_allows_idle(self):
        self.assertEqual(set(matching([[10, 9], [9, 0], [-1, -1]])), {(0, 1), (1, 0)})
        self.assertEqual(matching([[], []]), [])
        rng = Random(20)
        for n, m in itertools.product(range(1, 5), repeat=2):
            values = [[rng.randrange(-3, 9) for _ in range(m)] for _ in range(n)]
            selected = matching(values)
            exhaustive = max(sum(values[i][j] for i, j in enumerate(ids) if j < m)
                             for ids in itertools.permutations(range(n+m), n))
            self.assertEqual(sum(values[i][j] for i, j in selected), exhaustive)
            self.assertEqual(len(set(i for i, _ in selected)), len(selected))
            self.assertEqual(len(set(j for _, j in selected)), len(selected))

    def test_card_and_gear_merges(self):
        economy = dict(mergeCount=3, itemMergeCount=2, mergeCountOverrides={"a": 2})
        card = dict(baseId="a", goldenId="b")
        self.assertEqual(merge_target(card, economy), (2, "b"))
        self.assertEqual(merge_target(dict(card, upgradeNum=3), economy), (3, "b"))
        self.assertIsNone(merge_target(dict(card, isGolden=True), economy))
        item = dict(itemType="EQUIP", goldenId="g", mergeable=True)
        self.assertEqual(merge_target(item, economy), (2, "g"))
        self.assertIsNone(merge_target(dict(item, mergeable=False), economy))

    def test_final_copy_can_merge_with_full_hand(self):
        from collections import Counter
        def plan(copies, funds, space):
            return purchase_group({"a": [(7, 3), (8, 3)]}, Counter(a=copies), {"a": (3, "b")},
                                  funds, space, lambda a, b: 8)
        self.assertEqual(plan(2, 3, 0), 7)
        self.assertIsNone(plan(1, 6, 0))
        self.assertIsNone(plan(1, 5, 1))
        self.assertEqual(plan(1, 6, 1), 7)

    def test_hidden_template_and_reject_mismatch(self):
        rules = {"rounds": {"15": dict(isBoss=True, isHidden=True, bossTemplates={"h": "t"})}}
        wave = dict(templateId="t", spawns=[{}], routes=[], timeLimit=None)
        match = dict(round=15, bossId="wrong", hiddenBossId="h", bossWaves=[dict(players=["p0"], wave=wave)])
        self.assertEqual(capture_wave(match, rules)["boss"], "h")
        wave["templateId"] = "other"
        with self.assertRaises(ValueError):
            capture_wave(match, rules)

    @unittest.skipUnless(paths()[0].exists() and paths()[1].exists(), "requires pinned simcore")
    @patch.dict("os.environ", {"SIMCORE_SOLO_SCALE": "shipped"})
    def test_real_seed_and_counterfactual(self):
        games = paired([25], workers=1, desktop=True)
        self.assertEqual([g["mode"] for g in games], [MODE, MODE])
        self.assertTrue(all(not g["result"]["simErrors"] for g in games))
        self.assertEqual(summary(games)["paired"]["common"], 13)
        last = games[1]["rounds"][-1]
        self.assertEqual(last["boss"], "boss_2")
        self.assertEqual(last["control"]["policy"], "v2")
        self.assertGreater(last["control"]["damage"], 0)
        self.assertGreater(last["counters"]["merges"], 0)
        self.assertGreater(last["counters"]["itemMerges"], 0)
        self.assertGreater(last["counters"]["itemsEquipped"], 0)
        self.assertAlmostEqual(last["pool"]["maxHp"]-last["pool"]["hp"], last["stats"]["bossDamage"])
        self.assertTrue(any(s.get("preview", {}).get("boss") for s in last["spawns"]))
