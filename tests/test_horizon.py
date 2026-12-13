from collections import Counter
from pathlib import Path
import tempfile
import unittest

from scripts.research import sample
from scripts.select_policy import load_results
from simulator.runtime import CORE_SHA256
from weiai.horizon import Style, branch, forecast, JESS, CARRY
from weiai.solo import Arena, ProtocolSimulator, paths


class HorizonTests(unittest.TestCase):
    def test_split_and_validation(self):
        splits = [set(sample(k,4096)) for k in ("train","select","test")]
        self.assertEqual(len(set.union(*splits)),12288)
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory)/"results.csv"
            line = f"pivot,{sample('test',1)[0]},stage,{CORE_SHA256}\n"
            file.write_text("policy,seed,stage,digest\n"+line,encoding="utf8")
            self.assertIn("pivot",load_results(file,"test"))
            with self.assertRaises(ValueError):
                load_results(file,"train")
            with file.open("a",encoding="utf8") as out:
                out.write(line)
            with self.assertRaises(ValueError):
                load_results(file,"test")

    def test_future_access_can_reverse_current_buy(self):
        args = (7,3,6,8,[11]*16,[5,8,11,12,13],[0.,0.,0.,.1,.4,.3,.25],2,False)
        short = forecast(*args,Style(depth=1))
        long = forecast(*args,Style(depth=4))
        self.assertNotEqual(max(short,key=short.get),max(long,key=long.get))
        self.assertNotIn("levelUp",forecast(14,3,*args[2:],Style()))
        self.assertNotIn("refresh",forecast(8,3,2,2,*args[4:],Style()))

    def test_dynamic_transition(self):
        style = Style()
        self.assertEqual(branch(7,8,3,{},40,2,style),"保血")
        self.assertEqual(branch(9,12,4,{},40,2,style),"奥术混编")
        self.assertEqual(branch(9,12,4,{},40,0,style),"追核心")
        self.assertEqual(branch(9,12,4,Counter([JESS,CARRY]),40,2,style),"叠层")

    @unittest.skipUnless(paths()[0].exists() and paths()[1].exists(),"pinned engine required")
    def test_complete_rollouts(self):
        binary,data = paths()
        with ProtocolSimulator(binary=binary,data=data) as sim:
            arena = Arena(sim)
            for name in ("boost","carry","capital","repeat"):
                g = arena.play(sample("train",1)[0],name,controls=False)
                self.assertFalse(g["result"]["simErrors"])
                self.assertTrue(any(w["operation"]["forecast"] for w in g["rounds"]))
                self.assertTrue(all(w["operation"]["route"] for w in g["rounds"]))
                self.assertFalse(any("control" in w for w in g["rounds"]))
