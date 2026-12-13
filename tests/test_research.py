import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from agents import HeuristicAgent, HeuristicConfig, PolicySpec, RandomAgent
from agents.heuristic import Economy
from environments import CoopEnv, PlayerView, SoloEnv, legal_action_mask
from evaluation import evaluate, run_episode, summarize
from experiments.provenance import M1_COMMIT, VERSION_FIELDS, verify_source
from research.search import SearchSpace
from simulator import ProtocolSimulator, SimulatorError
from simulator.runtime import file_sha256


class ResearchUnitTests(unittest.TestCase):
    def test_mask_action_bounds_and_terminal(self) -> None:
        self.assertEqual(legal_action_mask(2, 5), bytes([1, 1, 0, 0, 0]))
        self.assertEqual(legal_action_mask(0, 5), bytes(5))
        with self.assertRaises(ValueError):
            legal_action_mask(6, 5)
        with self.assertRaises(ValueError):
            legal_action_mask(True, 5)

    def test_random_repeatability_and_heuristic_priorities(self) -> None:
        state = {"round": 1, "funds": 4, "shop": {"freeRefreshes": 0, "slots": [
            {"kind": "chess", "id": "a"}, {"kind": "chess", "id": "b"},
        ]}, "hand": [], "temp": [], "board": {}}
        view = PlayerView(0, state, ('["buy",0]', '["buy",1]', '["end"]'), False, None)
        agent = RandomAgent()
        agent.reset(10)
        first = [agent.act(view) for _ in range(20)]
        agent.reset(10)
        self.assertEqual(first, [agent.act(view) for _ in range(20)])
        self.assertEqual(set(first), {0, 1, 2})
        config = HeuristicConfig(lineup=("b",), bands=("band_y",), equipment=("item_y",))
        agent = HeuristicAgent(config)
        self.assertEqual(agent.act(view), 1)
        self.assertEqual(agent.act(replace(view, actions=('["pickBand","band_x"]', '["pickBand","band_y"]'))), 1)
        state["hand"] = [{"kind": "item", "id": "item_x"}, {"kind": "item", "id": "item_y"}]
        state["board"] = {"0,0": {"kind": "chess", "id": "b"}}
        equip = replace(view, actions=('["equip","hand/0","board/0,0"]', '["equip","hand/1","board/0,0"]'))
        self.assertEqual(agent.act(equip), 1)
        refreshing = replace(view, actions=('["refresh"]', '["end"]'))
        agent = HeuristicAgent(replace(config, economy=Economy(paid_refreshes_per_round=1)))
        self.assertEqual([agent.act(refreshing), agent.act(refreshing)], [0, 1])
        state["round"] += 1
        self.assertEqual(agent.act(refreshing), 0)

    def test_search_keeps_distinct_candidate_specs(self) -> None:
        space = SearchSpace.from_json({"lineups": [[], ["a"]], "bands": [["b"]],
                                       "equipment": [["i"]], "economies": [{}, {"reserve": 5}]})
        candidates = list(space.candidates())
        self.assertEqual(len({candidate.config for candidate in candidates}), 4)
        self.assertEqual(list(space.candidates(limit=2)), candidates[:2])
        with self.assertRaises(ValueError):
            list(SearchSpace(lineups=()).candidates())

    def test_manifest_rejects_stale_and_mixed_source(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory)
            files = {}
            for name in ("training/rollout.py", "environments/match.py", "requirements.txt"):
                path = root / name
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"approved")
                files[name] = file_sha256(path)
            manifest = root / "sync_manifest.json"
            stale = "d61ee2235678ab7bca492302c051640ad608817c"
            manifest.write_text(json.dumps({**VERSION_FIELDS, "git_commit": stale,
                                             "source_files_sha256": files}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "differs from expected"):
                verify_source(M1_COMMIT, manifest, root=root)
            with self.assertRaisesRegex(ValueError, "independently"):
                verify_source(None, manifest, root=root)
            expected = "0123456789abcdef0123456789abcdef01234567"
            manifest.write_text(json.dumps({**VERSION_FIELDS, "git_commit": expected,
                                             "source_files_sha256": files}), encoding="utf-8")
            self.assertEqual(verify_source(expected, manifest, root=root)["git_commit"], expected)
            (root / "training/unlisted.py").touch()
            with self.assertRaisesRegex(ValueError, "unlisted source file"):
                verify_source(expected, manifest, root=root)
            (root / "training/rollout.py").write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "failed verification"):
                verify_source(expected, manifest, root=root)


class ResearchIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sim = ProtocolSimulator()
        cls.addClassCleanup(cls.sim.shutdown)
        cls.sim.start()

    def test_baselines_share_seeds_and_reproduce_full_solo_episode(self) -> None:
        env = SoloEnv(self.sim)
        random = (PolicySpec("random", "random"),)
        first, = evaluate(env, random, [8])
        second, = evaluate(env, random, [8])
        self.assertEqual(first, second)
        self.assertTrue(first.terminated)
        heuristic, = evaluate(env, (PolicySpec("heuristic", "heuristic"),), [8])
        self.assertEqual(heuristic.policy_seeds, first.policy_seeds)
        self.assertNotEqual(heuristic.trace_sha256, first.trace_sha256)
        self.assertEqual(summarize([first])["completed"], 1)

    def test_real_coop_victory_training_data_remains_seat_scoped(self) -> None:
        case = json.loads((Path(__file__).parent / "fixtures/coop_victory.json").read_bytes())
        env = CoopEnv(self.sim, case["mode"])
        assertions = self

        class Replay:
            def __init__(self, seat: int) -> None:
                self.seat = seat
                self.actions = [action for owner, action in case["actions"] if owner == seat]

            def reset(self, seed: int) -> None:
                self.remaining = iter(self.actions)

            def act(self, view: PlayerView) -> int:
                assertions.assertEqual(view.seat, self.seat)
                assertions.assertFalse({"players", "pool", "itemDebt", "hiddenBossId", "outcome"} & view.state.keys())
                action = next(self.remaining)
                index = [json.loads(label) for label in view.actions].index(action)
                assertions.assertEqual(view.action_mask(len(view.actions) + 1)[-1], 0)
                view.state["policy_mutation"] = True
                return index

        episode = run_episode(env, [Replay(seat) for seat in range(4)], case["seed"], capture=True)
        self.assertIs(episode.victory, True)
        self.assertTrue(any(seat.lineup for seat in episode.seats))
        self.assertEqual(sum(episode.decisions_by_seat), len(case["actions"]))
        self.assertEqual([traj.seat for traj in episode.trajectories], list(range(4)))
        for trajectory in episode.trajectories:
            self.assertTrue(trajectory.terminated)
            self.assertFalse(trajectory.truncated)
            self.assertTrue(all("policy_mutation" not in sample.state for sample in trajectory.decisions))
            self.assertEqual(sum(sample.reward for sample in trajectory.decisions), 1.0)
        score = summarize([episode])
        self.assertEqual(score["clear_rate"], 1.0)
        self.assertEqual(score["main_boss_win_rate"], 1.0)
        self.assertGreater(score["funds_spent_to_gained"], 0)

    def test_truncation_and_failed_action_release_match(self) -> None:
        env = CoopEnv(self.sim)
        episode = run_episode(env, [RandomAgent() for _ in range(4)], 9, max_steps=1, capture=True)
        self.assertEqual(episode.reason, "step_limit")
        self.assertIsNone(episode.victory)
        self.assertIsNone(summarize([episode])["clear_rate"])
        self.assertTrue(all(traj.truncated for traj in episode.trajectories))

        class Invalid(RandomAgent):
            def act(self, view: PlayerView) -> int:
                return len(view.actions)

        solo = SoloEnv(self.sim)
        with self.assertRaisesRegex(ValueError, "illegal index"):
            run_episode(solo, [Invalid()], 9)
        with self.assertRaises(SimulatorError):
            solo.observe(0)
