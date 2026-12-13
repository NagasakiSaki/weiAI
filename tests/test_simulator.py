"""Integration tests using the real pinned simcore executable and release data."""

import hashlib
import json
import shutil
import unittest
from pathlib import Path
from random import Random
from tempfile import TemporaryDirectory

from simulator import EngineRejected, Observation, ProtocolSimulator, Session, SimulatorError
from simulator.client import JSONObject
from simulator.runtime import DEFAULT_DATA, GAME_VERSION


class SimulatorIntegrationTest(unittest.TestCase):
    def setUp(self) -> None:
        self.sim = ProtocolSimulator()
        self.addCleanup(self.sim.shutdown)
        with self.assertLogs("simulator.client", level="INFO"):
            self.sim.start()

    def _assert_seats(self, snapshot: Observation, seats: int, mode: str) -> None:
        self.assertEqual(snapshot.state["match"]["modeId"], mode)
        self.assertEqual(snapshot.state["match"]["version"], GAME_VERSION)
        self.assertEqual(snapshot.state["match"]["isSolo"], seats == 1)
        self.assertEqual([row["playerId"] for row in snapshot.state["players"]],
                         [f"p{seat}" for seat in range(seats)])

    def _play(self, mode: str | int, seats: int, seed: int) -> tuple[str, set[int], JSONObject]:
        rng = Random(seed)
        trace = hashlib.sha256()
        current = self.sim.reset(mode, seed, seats)
        acted = set()
        for _ in range(2_000):
            trace.update(json.dumps((current.state, current.legal, current.result),
                                    sort_keys=True).encode("utf-8"))
            if current.done:
                self.assertIsNone(current.decision)
                self.assertEqual(self.sim.legal_actions(current.session), ())
                self.assertIsNotNone(current.result)
                assert current.result is not None
                self.assertIn("victory", current.result)
                self.assertGreater(current.result["roundsPassed"], 0)
                with self.assertRaisesRegex(EngineRejected, "match has ended"):
                    self.sim.step(current.session, [])
                self.sim.close(current.session)
                return trace.hexdigest(), acted, current.result
            assert current.decision is not None
            acted.add(current.decision.seat)
            self.assertTrue(current.legal)
            action = ["end"] if ["end"] in current.legal else rng.choice(current.legal)
            current = self.sim.step(current.session, action, decision_id=current.decision.id)
        self.fail(f"mode {mode!r} did not finish within 2,000 steps")

    def test_solo_init_observe_step_and_end(self) -> None:
        root = self.sim.reset("mode_single_20", 1, 1)
        self._assert_seats(root, 1, "mode_single_20")
        self.assertEqual(root, self.sim.observe(root.session))
        self.assertEqual(root.legal, self.sim.legal_actions(root.session, player=0))
        first = self.sim.step(root.session, root.legal[0])
        self.assertNotEqual(root.decision, first.decision)
        _, seats, _ = self._play("mode_single_20", 1, 7)
        self.assertEqual(seats, {0})

    def test_coop_init_observe_all_four_seats_act_and_end(self) -> None:
        root = self.sim.reset(2, 1, 4)
        self._assert_seats(root, 4, "mode_multi_normal")
        self.assertEqual(root, self.sim.observe(root.session))
        self.assertEqual(self.sim.legal_actions(root.session, player=1), ())
        with self.assertRaises(NotImplementedError):
            self.sim.observe(root.session, player=0)
        _, seats, _ = self._play(2, 4, 7)
        self.assertEqual(seats, {0, 1, 2, 3})

    def test_fixed_seed_replays_full_state_across_processes(self) -> None:
        cases = [("mode_single_20", 1), ("mode_multi_normal", 4)]
        expected = [self._play(mode, seats, 19) for mode, seats in cases]
        with self.assertLogs("simulator.client", level="INFO"):
            self.sim.shutdown()
            self.sim.start()
        self.assertEqual([self._play(mode, seats, 19) for mode, seats in cases], expected)

    def test_rejected_actions_and_reset_preserve_existing_session(self) -> None:
        view = self.sim.reset("mode_single_20", 42, 1)
        with self.assertRaisesRegex(EngineRejected, "illegal action"):
            self.sim.step(view.session, ["not-a-command"])
        with self.assertRaisesRegex(EngineRejected, "stale decision"):
            self.sim.step(view.session, view.legal[0], decision_id=0)
        with self.assertRaisesRegex(EngineRejected, "solo modes require one seat"):
            self.sim.reset("mode_single_20", 42, 4)
        self.assertEqual(view, self.sim.observe(view.session))

    def test_clone_reseed_and_drop(self) -> None:
        root = self.sim.reset("mode_single_20", 1, 1)
        fork = self.sim.clone(root.session)
        reseeded = self.sim.clone(root.session, seed=87)
        self.assertEqual(fork.state, root.state)
        self.assertEqual(reseeded.state["match"]["seed"], 87)
        self.assertNotEqual(fork.session.id, root.session.id)
        next_fork = self.sim.step(fork.session, fork.legal[0])
        self.assertEqual(root, self.sim.observe(root.session))
        next_root = self.sim.step(root.session, root.legal[0])
        self.assertEqual(next_fork.state, next_root.state)
        self.sim.close(fork.session)
        with self.assertRaisesRegex(SimulatorError, "session is closed"):
            self.sim.observe(fork.session)
        self.sim.close(root.session)
        self.assertEqual(self.sim.observe(reseeded.session), reseeded)
        self.sim.close(reseeded.session)

    def test_reset_and_restart_invalidate_stale_handles(self) -> None:
        original = self.sim.reset("mode_single_20", 1, 1)
        branch = self.sim.clone(original.session)
        root = self.sim.reset(2, 2, 4)
        self.assertEqual(original.session.id, root.session.id)
        for stale in (original.session, branch.session, Session(root.session.id)):
            with self.assertRaisesRegex(SimulatorError, "session is closed"):
                self.sim.observe(stale)
        self.assertEqual(root, self.sim.observe(root.session))
        self.sim.shutdown()
        self.sim.shutdown()
        with self.assertRaisesRegex(SimulatorError, "session is closed"):
            self.sim.observe(root.session)

    def test_battle_settlement_uses_existing_process(self) -> None:
        root = self.sim.reset("mode_single_20", 1, 1)
        spec: JSONObject = {
            "kind": "normal", "version": GAME_VERSION, "seed": 1,
            "stageId": "act3autochess_m01", "rect": {"r0": 9, "r1": 12, "c0": 2, "c1": 10},
            "players": [{"playerId": "p0"}],
            "spawns": [{"enemyKey": "enemy_1000_gopro_2", "time": 0, "route": {
                "start": {"row": 9, "col": 2}, "end": {"row": 9, "col": 10},
            }}],
        }
        result = self.sim.battle(spec)
        self.assertGreater(result["frames"], 0)
        self.assertEqual(result["leaks"], 1)
        self.assertIs(result["victory"], False)
        self.assertEqual(result, self.sim.battle(spec))
        self.assertEqual(root, self.sim.observe(root.session))
        with self.assertRaisesRegex(ValueError, "battle spec must declare version"):
            self.sim.battle({**spec, "version": "act3autochess@V3_1"})

    def test_start_rejects_missing_data_and_reaps_process(self) -> None:
        with TemporaryDirectory() as tmp:
            sim = ProtocolSimulator(data=Path(tmp))
            self.addCleanup(sim.shutdown)
            with self.assertLogs("simulator.client", level="WARNING"):
                with self.assertRaisesRegex(SimulatorError, "backups.json"):
                    sim.start()
            with self.assertRaisesRegex(SimulatorError, "start the simulator"):
                sim.reset(2, 1, 4)

    def test_start_rejects_data_from_another_version(self) -> None:
        with TemporaryDirectory() as tmp:
            copy = Path(tmp) / "data"
            shutil.copytree(DEFAULT_DATA, copy)
            config_file = copy / "season" / "config.json"
            config = json.loads(config_file.read_text(encoding="utf-8"))
            config["version"]["id"] = "act3autochess@V3_1"
            config_file.write_text(json.dumps(config), encoding="utf-8")
            with self.assertLogs("simulator.client", level="WARNING"):
                with self.assertRaisesRegex(SimulatorError, "expected act3autochess@V3_1_1"):
                    with ProtocolSimulator(data=copy):
                        self.fail("simcore accepted an incompatible season")

    def test_same_version_with_changed_core_bytes_is_rejected(self) -> None:
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(DEFAULT_DATA, data)
            with (data / "season" / "config.json").open("ab") as out:
                out.write(b"\n")
            with self.assertRaisesRegex(SimulatorError, "core data SHA-256"):
                with ProtocolSimulator(data=data):
                    self.fail("modified core data accepted")


if __name__ == "__main__":
    unittest.main()
