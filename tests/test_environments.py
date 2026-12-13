import json
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path

from environments import CoopEnv, SoloEnv
from environments.gym_solo import SoloGymEnv
from environments.match import _project
from simulator import ProtocolSimulator, SimulatorError


class EnvironmentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sim = ProtocolSimulator()
        self.addCleanup(self.sim.shutdown)
        self.sim.start()

    def test_victory_through_agent_environment(self) -> None:
        case = json.loads((Path(__file__).parent / "fixtures/solo_victory.json").read_bytes())
        env = SoloEnv(self.sim, case["mode"])
        env.reset(case["seed"])
        for action in case["actions"]:
            view = env.observe(0)
            index = [json.loads(label) for label in view.actions].index(action)
            env.step(view, index)
        end = env.observe(0)
        self.assertTrue(end.done)
        self.assertIs(end.victory, True)
        self.assertEqual(end.state["outcome"]["reason"], "victory")
        self.assertEqual(end.actions, ())
        self.assertIsNone(env.current_player)
        env.drop()

    def test_four_seat_rollout_and_replay(self) -> None:
        env = CoopEnv(self.sim)
        def rollout() -> list:
            env.reset(19)
            trace = []
            while env.current_player is not None:
                seat = env.current_player
                view = env.observe(seat)
                inactive = env.observe((seat + 1) % 4)
                self.assertEqual(inactive.actions, ())
                with self.assertRaises(SimulatorError):
                    env.step(inactive, 0)
                trace.append((seat, view.state, view.actions))
                action = '["end"]'
                env.step(view, view.actions.index(action) if action in view.actions else 0)
                self.assertLess(len(trace), 1000)
            self.assertEqual({s for s, _, _ in trace}, set(range(4)))
            self.assertEqual(len({env.observe(s).victory for s in range(4)}), 1)
            return trace
        self.assertEqual(rollout(), rollout())

    def test_all_four_players_share_real_victory(self) -> None:
        case = json.loads((Path(__file__).parent / "fixtures/coop_victory.json").read_bytes())
        env = CoopEnv(self.sim, case["mode"])
        env.reset(case["seed"])
        for seat, action in case["actions"]:
            self.assertEqual(env.current_player, seat)
            def replay(view):
                self.assertEqual(view.seat, seat)
                return [json.loads(s) for s in view.actions].index(action)
            policies = [lambda _: self.fail("inactive policy received a view")] * 4
            policies[seat] = replay
            env.run_turn(policies)
        self.assertIsNone(env.current_player)
        for seat in range(4):
            self.assertIs(env.observe(seat).victory, True)
            self.assertEqual(env.observe(seat).state["outcome"]["reason"], "victory")
            self.assertEqual(env.legal_actions(seat), ())

    def test_hidden_fields_do_not_change_observation_or_menu(self) -> None:
        o = self.sim.reset(2, 19, 4)
        expected, _ = _project(o, 0, frozenset())
        changed = deepcopy(o)
        changed = replace(changed, legal=changed.legal + (["useCommand", "sentinel", {}],))
        changed.state["players"][1] = {"private": "sentinel"}
        changed.state["match"]["hiddenBossId"] = "sentinel"
        changed.state.update(pool="sentinel", itemDebt="sentinel")
        changed.state["players"][0]["shop"]["future"] = "sentinel"
        changed.state["players"][0]["shop"]["slots"].append({"id": "x", "future": "sentinel"})
        own, _ = _project(changed, 0, frozenset())
        self.assertNotIn("sentinel", repr(own))
        own.state["shop"]["slots"].pop()
        self.assertEqual(expected.state, own.state)
        self.assertEqual(expected.actions, own.actions)

    def test_forks_stale_views_and_bounds(self) -> None:
        env = CoopEnv(self.sim)
        env.reset(42)
        fork = env.clone()
        view = env.observe(0)
        with self.assertRaises(ValueError):
            env.step(view, -1)
        with self.assertRaises(SimulatorError):
            fork.step(view, 0)
        fork.step(fork.observe(0), 0)
        self.assertIs(view, env.observe(0))
        env.step(view, 0)
        with self.assertRaises(SimulatorError):
            env.step(view, 0)
        env.reset(43)
        with self.assertRaises(SimulatorError):
            fork.observe(0)
        env.drop()
        with self.assertRaises(SimulatorError):
            env.observe(0)

    def test_gym_mask_and_terminal_reward(self) -> None:
        case = json.loads((Path(__file__).parent / "fixtures/solo_victory.json").read_bytes())
        gym = SoloGymEnv(case["mode"])
        self.addCleanup(gym.close)
        obs, info = gym.reset(seed=case["seed"])
        for action in case["actions"]:
            self.assertTrue(gym.observation_space.contains(obs))
            menu = json.loads(obs)["actions"]
            index = [json.loads(s) for s in menu].index(action)
            self.assertEqual(int(info["action_mask"].sum()), len(menu))
            self.assertEqual(info["action_mask"][index], 1)
            obs, reward, done, truncated, info = gym.step(index)
            self.assertFalse(truncated)
            self.assertEqual(reward, 1.0 if done else 0.0)
        self.assertTrue(done)
        self.assertEqual(reward, 1.0)
        self.assertFalse(info["action_mask"].any())
