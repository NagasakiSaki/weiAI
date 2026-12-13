from dataclasses import asdict, replace
import json
import unittest

from agents import EndBiasedRandomAgent, HeuristicConfig, HeuristicV2, PolicySpec
from agents.catalog import Gear, SeasonCatalog, Unit
from environments import CoopEnv, PlayerView
from evaluation import evaluate
from research.diagnostics import SeatAudit, classify
from simulator import ProtocolSimulator


def catalog() -> SeasonCatalog:
    return SeasonCatalog(
        {"weak": Unit(dps=250), "strong": Unit(tier=5, dps=700)},
        {"damage": Gear(2, True, .30, 0, 0)},
        {}, {}, 1, 8, frozenset(),
    )


def piece(ident: str, kind: str = "chess") -> dict:
    return {"id": ident, "kind": kind, "items": [], "dir": "RIGHT"}


class StrategyQualityTests(unittest.TestCase):
    def test_v2_swaps_upgrades_and_equips_useful_items(self) -> None:
        swap = '["move","hand/0",{"area":"board","col":7,"row":10},"RIGHT"]'
        state = {
            "round": 4, "bandId": None, "funds": 0, "lp": 20,
            "hand": [piece("strong")], "temp": [], "board": {"10,7": piece("weak")},
            "shop": {"level": 3, "upgradePrice": 8, "freeRefreshes": 0, "slots": []},
        }
        view = PlayerView(0, state, ('["end"]', swap), False, None)
        agent = HeuristicV2(catalog(), "", HeuristicConfig())
        self.assertEqual(agent.act(view), 1)
        state["board"]["10,7"], state["hand"][0] = state["hand"][0], state["board"]["10,7"]
        self.assertEqual(agent.act(view), 0)
        state["hand"][0] = piece("damage", "item")
        equip = '["equip","hand/0","board/10,7"]'
        self.assertEqual(agent.act(replace(view, actions=('["end"]', equip))), 1)

    def test_v2_clears_temp_token_with_full_hand(self) -> None:
        state = {
            "round": 12, "bandId": None, "funds": 5,
            "hand": [piece("weak"), piece("strong")],
            "temp": [piece("token", "token")], "board": {},
            "shop": {"upgradePrice": 8, "freeRefreshes": 0, "slots": []},
        }
        shift = '["move","temp/0",{"area":"hand","idx":0}]'
        view = PlayerView(1, state, ('["freeze"]', shift, '["sell","hand/0"]'), False, None)
        agent = HeuristicV2(catalog(), "", HeuristicConfig())
        self.assertEqual(agent.act(view), 2)
        state["hand"][0] = None
        self.assertEqual(agent.act(replace(view, actions=view.actions[:2])), 1)

    def test_diagnostics_separate_evidence_and_end_choice(self) -> None:
        self.assertEqual(classify("step_limit", None, None, None)["outcome"], "decision_budget_exhausted")
        self.assertIsNone(classify("step_limit", None, None, None)["simulator_error_evidence"])
        self.assertTrue(classify("error", False, False, 0)["simulator_error_evidence"])
        self.assertTrue(classify("defeat", False, False, 1)["simulator_error_evidence"])
        self.assertEqual(classify("victory", True, False, 0)["outcome"], "main_clear_hidden_defeat")
        audit = SeatAudit(catalog())
        move = '["move","board/10,7",{"area":"board","col":7,"row":10},"RIGHT"]'
        audit.observe({"board": {"10,7": piece("weak")}}, ('["end"]', move), 1)
        self.assertEqual(audit.result()["signals"]["same_position_and_direction_moves"], 1)
        self.assertEqual(audit.result()["expected_end_choices_under_uniform_menu"], 0.5)

    def test_end_bias_control_is_deterministic_and_legal(self) -> None:
        view = PlayerView(3, {}, ('["end"]', *(str(i) for i in range(1, 100))), False, None)
        agent = EndBiasedRandomAgent()
        agent.reset(42)
        first = [agent.act(view) for _ in range(400)]
        agent.reset(42)
        self.assertEqual(first, [agent.act(view) for _ in range(400)])
        self.assertTrue(all(0 <= index < len(view.actions) for index in first))
        self.assertGreater(first.count(0), 20)

    def test_v2_real_coop_records_diagnostics_outside_training_trajectory(self) -> None:
        with ProtocolSimulator() as sim:
            season = SeasonCatalog.load(sim.data)
            spec = PolicySpec("v2", "heuristic-v2")
            episode, = evaluate(CoopEnv(sim, "mode_multi_normal"), (spec,) * 4, [11],
                                catalog=season, diagnostics=True, max_steps=600, capture=True)
        self.assertTrue(episode.terminated)
        self.assertEqual(episode.diagnostics["sim_reported_errors"], 0)
        self.assertEqual(len(episode.diagnostics["seats"]), 4)
        forbidden = {"players", "pool", "itemDebt", "hiddenBossId", "simErrors", "bossPool"}
        for trajectory in episode.trajectories:
            data = asdict(trajectory)
            self.assertEqual(set(data), {"seat", "policy_seed", "decisions", "terminated", "truncated"})
            for step in data["decisions"]:
                self.assertFalse(forbidden & step["state"].keys())
                self.assertLess(step["action_index"], step["legal_count"])
        self.assertNotIn("diagnostics", json.dumps(asdict(episode.trajectories[0])))
