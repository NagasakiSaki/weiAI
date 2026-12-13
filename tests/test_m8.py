import json
import os
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from environments.weigym import WeiGym
from simulator.runtime import DEFAULT_BINARY, DEFAULT_DATA
from weiai.engine import bind_database, identity


class MigrationTests(unittest.TestCase):
    def test_isolation(self):
        with TemporaryDirectory() as folder:
            research = Path(folder)/"patch"
            research.write_bytes(b"one")
            def current():
                return identity(DEFAULT_BINARY, research, DEFAULT_DATA)
            initial = current()
            self.assertEqual((initial["mode"],initial["difficulty"]),("mode_single_13",13))
            self.assertEqual(initial["release"], "v0.2.2")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            bind_database(db, initial)
            bind_database(db, current())
            for key,val in [("SIMCORE_COMBAT_TIME_SCALE","1.75"), ("SIMCORE_SOLO_SCALE","shipped")]:
                with patch.dict(os.environ,{key:val}), self.assertRaises(ValueError):
                    bind_database(db,current())
            research.write_bytes(b"two")
            with self.assertRaises(ValueError):
                bind_database(db,current())

    def test_legacy_db_remains_intact(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("CREATE TABLE jobs(id TEXT)")
        db.execute("INSERT INTO jobs VALUES('prior')")
        with self.assertRaises(ValueError):
            bind_database(db,dict(digest="new"))
        self.assertEqual(db.execute("SELECT id FROM jobs").fetchall(),[("prior",)])

    def test_fitted_wei_gym(self):
        env = WeiGym()
        self.addCleanup(env.close)
        obs,_ = env.reset(seed=182925)
        self.assertEqual(env._match._current().state["match"]["modeId"],"mode_single_13")
        for _ in range(100):
            menu = json.loads(obs)["actions"]
            if '["end"]' in menu:
                break
            obs,_,done,_,_ = env.step(0)
            self.assertFalse(done)
        i = menu.index('["end"]')
        self.assertNotIn("seed",json.loads(obs)["state"])
        out = env.probes([11,22],[i])
        self.assertEqual(out,env.probes([22,11],[i])[::-1])
        with self.assertRaises(ValueError):
            env.probes([1],[-1])
        with env.scenario(11) as fork:
            self.assertEqual(fork._match._current().state["match"]["modeId"],"mode_single_13")
            self.assertEqual(fork.observe()[0],obs)
            with self.assertRaises(RuntimeError):
                fork.reset(seed=1)
            fork.step(i)
        self.assertEqual(obs, env.observe()[0])
        self.assertEqual(out,env.probes([11,22],[i]))
