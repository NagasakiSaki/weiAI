import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from weiai import autotrain as auto
from weiai.lab import Lab


class Automation(unittest.TestCase):
    def test_fresh_seeds_and_budget(self):
        used=set()
        for preset,n in (("standard",208),("deep",480),("quick",18)):
            c=auto.make_plan(dict(preset=preset,cycles=2),3,used)
            self.assertEqual(c["perCycle"],n)
            self.assertEqual(c["workers"],3)
            for train,screen,test in c["blocks"]:
                self.assertLess(max(train),min(screen))
                self.assertLess(max(screen),min(test))
        self.assertEqual(len(used),2*(108+256+9))
        for arg in [dict(cycles=True),dict(workers=0),dict(seed=1),dict(preset=[])]:
            with self.assertRaises(ValueError):
                auto.make_plan(arg,4,set())

    def test_prior_only_once(self):
        self.assertEqual(auto.merge({"a":[1,1]},{"a":[1,1]}),{"a":[2,1.6]})

    def test_promotion(self):
        for wins,screen,promote in [(7,True,True),(5,True,False),(8,False,False)]:
            job=dict(config=auto.make_plan({},2,set()),initial=dict(memory={"a":[3,2]},champion={}))
            results={}
            for stage,group,seeds in auto.batches(job,results):
                results[stage]=[]
                for name in group:
                    for i,seed in enumerate(seeds):
                        win=int((name=="broad" and screen) or (name=="candidate" and i<wins))
                        results[stage].append(dict(seed=seed,policy=name,stage="X",win=win,
                                                   fraction=0,passed=0,lesson=None))
            self.assertEqual(sum(map(len,results.values())),job["config"]["perCycle"])
            cp=job["checkpoint"]
            self.assertEqual(cp["history"][0]["promoted"],promote)
            self.assertEqual(bool(cp["champion"]),promote)
            list(auto.batches(job,results))
            self.assertEqual(job["checkpoint"],cp)

    def test_interruption_and_inheritance(self):
        with tempfile.TemporaryDirectory() as folder, patch("weiai.lab.threading.Thread.start"), patch(
                "weiai.lab.research_binary",return_value=Path(__file__)):
            file=Path(folder)/"test.db"
            lab=Lab(file)
            first=lab.action("start",config=dict(mode="auto"))
            lab.db.close()
            lab=Lab(file)
            self.assertEqual(lab.status()["state"],"paused")
            lab.action("resume",first)
            j=lab.jobs[first]
            j.update(state="done",checkpoint=dict(memory={"x":[3,1]},champion={},history=[]))
            lab.active=None
            lab.save(j)
            second=lab.action("start",config=dict(mode="auto"))
            self.assertEqual(lab.status(second)["source"],first)
            self.assertEqual(lab.status(second)["memorySize"],1)
            self.assertEqual(lab.status(first,True)["champion"],{})
            lab.db.close()
