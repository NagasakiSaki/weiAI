import unittest
from collections import Counter
from pathlib import Path

from scripts.future_eval import panel
from weiai.curriculum import (records, training_seeds, group, learn, validate_plan, fingerprint,
                              remember, examine, plan)
from weiai.future import Future, research_binary, worlds, copy_agent
from weiai.solo import Arena, ProtocolSimulator, public_choices


def config(**more):
    return dict(dict(seed=4321,mode="lesson",workers=1,samples=2,width=3,depth=2,
                     turn=0,decision=0,cases=16,back=1,test=8),**more)


class PlanTests(unittest.TestCase):
    def test_panels(self):
        history=records()
        self.assertEqual(len(set(panel())),1024)
        self.assertFalse(set(panel()).intersection(history))
        self.assertEqual(len(set(training_seeds(256,3))),256)
        counts=Counter(group(history[s]) for s in training_seeds(8,3))
        self.assertEqual(counts,{"胜局":1,"前期":1,"后期":3,"Boss":3})
        self.assertEqual(validate_plan(config()),32)
        self.assertEqual(validate_plan(config(mode="paired")),16)
        for invalid in [dict(cases=257),dict(samples=1),dict(width=0),dict(workers=True)]:
            with self.assertRaises(ValueError):
                validate_plan(config(**invalid))

    def test_matched_curricula(self):
        data={"回溯学习":[]}
        def seeds(mode):
            return list(plan(config(mode=mode),data))
        self.assertEqual(seeds("lesson")[-1][2],seeds("uniform")[-1][2])
        self.assertNotEqual(seeds("lesson")[0][2],seeds("uniform")[0][2])

    def test_no_original_outcome_as_label(self):
        event=dict(context="中稳",kinds=["主力","装备"],outcomes=[[[0,1,1,0,10],[1,1,8,50000,14]]])
        a=dict(original=1,lesson=event)
        self.assertEqual(learn([a]),learn([dict(a,original=0)]))
        self.assertGreater(learn([a])["中稳|主力|装备"][1],0)
        self.assertEqual(learn([dict(lesson=None)]),{})


@unittest.skipUnless(research_binary().exists(),"build scripts.build_scenario first")
class ScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Original R14 fixture uses the published table, before difficulty interpolation.
        from unittest.mock import patch
        with patch.dict("os.environ", {"SIMCORE_SOLO_SCALE": "shipped"}):
            cls.sim=ProtocolSimulator(binary=research_binary())
            cls.sim.start()
        cls.addClassCleanup(cls.sim.shutdown)
        cls.arena=Arena(cls.sim)

    def prepare(self,seed,turn):
        e=self.arena.env
        e.reset(seed)
        self.addCleanup(e.drop)
        e.economy_actions=True
        a=Future(self.arena.catalog,self.arena.tables,e._current().state["match"]["stageId"])
        for _ in range(800):
            v=e.observe(0)
            remember(a,v)
            a.observe_public(public_choices(e._current().state))
            i=a.act(v)
            if v.state["round"]==turn and v.actions[i]=='["end"]':
                return e,a,v,i
            if e.step(v,i):
                break
        self.fail("fixture never reached target")

    def test_hidden_swap_rebuild_and_public_projection(self):
        e,a,v,i=self.prepare(182925,7)
        original=e._current()
        public=public_choices(original.state)
        self.assertNotIn("bossId",public["match"])
        tag=fingerprint(v,public)
        sampled=set()
        for s in worlds(7,16):
            f=e.clone(s,seen=a.seen)
            try:
                m=f._current().state["match"]
                sampled.add(m["bossId"])
                self.assertFalse(a.seen.intersection(m["bannedChess"]))
                self.assertEqual(tag,fingerprint(f.observe(0),public_choices(f._current().state)))
                other=f.clone(771,seen=a.seen)
                try:
                    st=other._current().state
                    obs=(st["match"]["wave"],st["match"]["bossId"],st["match"]["hiddenBossId"],st["pool"])
                    if s==worlds(7,1)[0]:
                        expected=obs
                        probe=other.probes(other.observe(0),[72,92],[i])
                    self.assertEqual(expected,obs)
                    self.assertEqual(probe,other.probes(other.observe(0),[72,92],[i]))
                finally:
                    other.drop()
            finally:
                f.drop()
        self.assertGreater(len(sampled),1)
        self.assertIs(e._current(),original)
        self.assertIs(e.observe(0),v)
        trial=copy_agent(a)
        trial.seen.clear()
        trial.notes.clear()
        self.assertTrue(a.seen and a.notes)

    def test_known_boss_and_repeatability(self):
        e,a,v,i=self.prepare(182925,14)
        known=e._current().state["match"]["bossId"]
        for s in (42,57,99):
            f=e.clone(s,seen=a.seen)
            self.assertEqual(known,f._current().state["match"]["bossId"])
            f.drop()
        self.assertEqual(e.probes(v,[1,2],[i]),list(reversed(e.probes(v,[2,1],[i]))))

    def test_new_engine_clear(self):
        game=self.arena.play(1871685080,"future",controls=False)
        self.assertTrue(game["result"]["victory"])
        boss=next(w for w in game["rounds"] if w["round"]==14)
        self.assertEqual(boss["pool"]["hp"],0)

    def test_replay(self):
        review=examine(self.arena,300847,turn=7,samples=2,width=3)
        self.assertTrue(review["verified"])
        self.assertEqual(review["turn"],7)
        self.assertEqual(len(review["lesson"]["outcomes"]),2)
        self.assertEqual(len(review["lesson"]["names"]),3)
        self.assertNotIn("seed",review["lesson"]["state"])
