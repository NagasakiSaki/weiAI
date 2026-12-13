import csv
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from weiai.lab import Lab, validate, ranking, stages, STYLES


def config(**updates):
    return dict(dict(generations=2, population=3, train=2, select=3, test=5,
                     seed=1234, workers=1, base="capital", control="pivot"), **updates)


def simulated(seed, policy, style):
    return dict(seed=seed, policy=policy, stage="same", win=int(policy.endswith("02")),
                boss="b", passed=13, fraction=.6)


class LabTests(unittest.TestCase):
    def test_validation(self):
        self.assertEqual(validate(config()), 28)
        for invalid in [dict(train=True), dict(seed=0), dict(workers=7),
                        dict(population=1), dict(control="unknown"), dict(test=4097)]:
            with self.assertRaises(ValueError):
                validate(config(**invalid))

    def test_disjoint_and_repeatable(self):
        def generate():
            results, seen, groups = {}, set(), []
            for label, group, seeds in stages(config(), STYLES["capital"], results):
                self.assertFalse(seen.intersection(seeds))
                seen.update(seeds)
                groups.append((label,group,seeds))
                results[label] = [simulated(s,k,v) for s in seeds for k,v in group.items()]
            self.assertEqual(groups[0][1]["G01-02"], groups[1][1]["G02-01"])
            self.assertEqual(list(groups[-1][1]), ["G02-02","pivot"])
            return groups
        self.assertEqual(generate(),generate())

    def test_tiebreak_counts_missed_boss(self):
        rows = [simulated(i,p,None) for i in range(2) for p in ("a","b")]
        rows[0].update(boss="", fraction=0)
        rows[2].update(fraction=1)
        self.assertEqual(ranking(rows)[0]["name"],"b")

    def test_resume_and_use_winner(self):
        with tempfile.TemporaryDirectory() as root, patch(
            "weiai.lab.ProcessPoolExecutor", side_effect=lambda n,initializer:ThreadPoolExecutor(n)
        ), patch("weiai.lab.play") as play:
            file = Path(root)/"lab.db"
            lab = Lab(file)
            def first(*args):
                lab.stop.set()
                return simulated(*args)
            play.side_effect = first
            key = lab.action("start",config=config())
            lab.thread.join()
            self.assertEqual(lab.jobs[key]["state"],"paused")
            self.assertEqual(lab.jobs[key]["done"],1)
            lab.db.close()
            lab = Lab(file)
            play.side_effect = simulated
            lab.action("resume",key)
            lab.thread.join()
            self.assertEqual(play.call_count,28)
            rows = list(csv.DictReader(io.StringIO(lab.export(key).decode("utf-8-sig"))))
            self.assertEqual(len({(r["phase"],r["policy"],r["seed"]) for r in rows}),28)
            self.assertEqual(lab.view(key,"")["job"]["best"],"G02-02")
            second = lab.action("start",config=config(base=key))
            lab.thread.join()
            self.assertEqual(lab.jobs[second]["parent"],lab.jobs[key]["winner"])
            lab.db.close()
