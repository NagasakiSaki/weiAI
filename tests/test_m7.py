import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from random import Random
from threading import Thread
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from agents.catalog import Gear, SeasonCatalog, Unit
from scripts.webui import Handler, LocalServer
from weiai import autotrain as auto
from weiai.advisor import offline_recommendations
from weiai.analyzer import FAILURE_TYPES, classify_failure, plan_dynamic_curriculum, summarize_failures
from weiai.lab import Lab
from weiai.quality import diagnose_training, summarize_validation_rows, wilson_interval
from weiai.resources import ResourceScheduler, ResourceSnapshot, SystemMonitor, recommend_workers
from weiai.strategy_v2 import ACTION_KINDS, FEATURE_DIM, StrategyGenome, ValuePolicyModel


def _snap(**kw):
    base = dict(
        cpu_percent=35.0,
        cpu_count=16,
        total_ram_mib=30000,
        free_ram_mib=12000,
        ram_percent=60.0,
        power_state="AC",
        battery_percent=100,
        disk_free_mib=50000,
        timestamp=1000.0,
    )
    base.update(kw)
    return ResourceSnapshot(**base)


class M7Tests(unittest.TestCase):
    def test_resource_scheduler_modes_and_throttling(self):
        snap_ok = _snap()
        self.assertEqual(recommend_workers("low", snap_ok)[0], 2)
        self.assertEqual(recommend_workers("balanced", snap_ok)[0], 4)
        self.assertEqual(recommend_workers("high", snap_ok)[0], 6)
        self.assertEqual(recommend_workers("unattended", snap_ok)[0], 6)

        # Low memory throttles concurrency
        snap_low_ram = _snap(free_ram_mib=3200)
        w_high, reason = recommend_workers("high", snap_low_ram, active_workers=0)
        self.assertEqual(w_high, 1)
        self.assertIn("内存", reason)

        # Battery power limits concurrency
        snap_bat = _snap(power_state="Battery", battery_percent=60)
        w_bat, reason_bat = recommend_workers("balanced", snap_bat)
        self.assertEqual(w_bat, 2)
        self.assertIn("电池", reason_bat)

        # High CPU scales down active workers
        snap_cpu = _snap(cpu_percent=93.0)
        w_cpu, reason_cpu = recommend_workers("balanced", snap_cpu, active_workers=4)
        self.assertEqual(w_cpu, 3)
        self.assertIn("CPU", reason_cpu)

        mon = SystemMonitor()
        s = mon.snapshot()
        self.assertGreater(s.total_ram_mib, 0)
        sched = ResourceScheduler("balanced", monitor=mon)
        self.assertGreaterEqual(sched.target_workers, 1)

    def test_failure_taxonomy_and_curriculum(self):
        self.assertEqual(len(FAILURE_TYPES), 11)
        early = classify_failure(dict(win=0, passed=5, stage="act3autochess_m04", boss="", fraction=0,
                                      telemetry=dict(earlyLeaks=10, r4Deployed=3)))
        self.assertEqual(early["primary"], "early_economy_collapse")

        boss = classify_failure(dict(win=0, passed=13, stage="act3autochess_m05", boss="boss_4", fraction=0.35,
                                     telemetry=dict(bossCoverRatio=0.9)))
        self.assertEqual(boss["primary"], "boss_dps_insufficient")

        pos = classify_failure(dict(win=0, passed=13, stage="act3autochess_m04", boss="boss_4", fraction=0.5,
                                    telemetry=dict(bossCoverRatio=0.4)))
        self.assertIn(pos["primary"], ("boss_dps_insufficient", "positioning_error"))

        summary = summarize_failures([early, boss, pos])
        self.assertEqual(summary["totalLosses"], 3)
        self.assertTrue(summary["breakdown"])

        forbidden = {1531000001, 1561000001}
        bank = [{"seed": 1501000005, "failure_type": "boss_dps_insufficient"},
                {"seed": 1531000001, "failure_type": "boss_dps_insufficient"}]
        plan = plan_dynamic_curriculum(
            failure_summary=summary,
            bank_entries=[e for e in bank if e["seed"] not in forbidden],
            total_cases=8,
            rng=Random(7),
            used_seeds=forbidden,
            exploration_ratio=0.25,
        )
        self.assertEqual(len(plan.selected_seeds), 8)
        self.assertFalse(forbidden.intersection(plan.selected_seeds))
        self.assertGreaterEqual(plan.exploration_seeds, 2)

    def test_value_policy_model_fitting(self):
        rng = Random(42)
        vs = []
        adv = {k: [] for k in ACTION_KINDS}
        for _ in range(30):
            f = [1.0] + [rng.random() for _ in range(FEATURE_DIM - 1)]
            vs.append((f, 0.2 + 0.6 * f[6], 1.0))
            adv["主力"].append((f, 0.8, 1.0))
            adv["refresh"].append((f, -0.6, 1.0))
        vm = ValuePolicyModel.fit(vs, adv)
        probe = [1.0] + [0.5] * (FEATURE_DIM - 1)
        self.assertGreater(vm.predict_action_bonus(probe, "主力"), vm.predict_action_bonus(probe, "refresh"))
        vm2 = ValuePolicyModel.from_dict(vm.to_dict())
        self.assertAlmostEqual(vm.predict_value(probe), vm2.predict_value(probe), places=5)

    def test_quality_monitor_diagnoses(self):
        lo, hi = wilson_interval(544, 1024)
        self.assertGreater(lo, 0.5)
        self.assertLess(hi, 0.6)

        ident = diagnose_training(
            promoted=False, screened=False, screen_gain=0.0, val_gain=0.0,
            behavior_change_rate=0.0, consecutive_no_improve=1, sim_errors=0,
            rescued=0, regressed=0, p_value=1.0,
        )
        self.assertEqual(ident["status"], "identical_policy")

        overfit = diagnose_training(
            promoted=False, screened=True, screen_gain=0.15, val_gain=-0.02,
            behavior_change_rate=0.2, consecutive_no_improve=1, sim_errors=0,
            rescued=2, regressed=3, p_value=0.8,
        )
        self.assertEqual(overfit["status"], "overfitting")

        inc = [dict(seed=i, win=int(i < 10), passed=12, boss="boss_1" if i < 20 else "", fraction=0.5, layers=100, level4=6, level5=10, route="决战") for i in range(40)]
        cand = [dict(seed=i, win=int(i < 16), passed=13, boss="boss_1" if i < 25 else "", fraction=0.7, layers=120, level4=6, level5=10, route="决战") for i in range(40)]
        q = summarize_validation_rows(
            inc, cand, cycle=1, cycle_seconds=60.0, promoted=True, screened=True,
            screen_gain=0.1, historical_best_rate=0.25, consecutive_no_improve=0,
        )
        self.assertEqual(q["rescued"], 6)
        self.assertGreater(q["behaviorChangeRate"], 0.0)
        self.assertEqual(q["diagnosis"]["status"], "effective_learning")

    def test_lab_budget_models_rollback_and_report(self):
        with tempfile.TemporaryDirectory() as folder, patch("weiai.lab.threading.Thread.start"), patch(
                "weiai.lab.research_binary", return_value=Path(__file__)):
            db_file = Path(folder) / "lab.sqlite"
            lab = Lab(db_file)
            key = lab.action("start", config=dict(
                mode="auto", preset="quick", durationMinutes=60, goal="target_50", resourceMode="low",
            ))
            st = lab.status(key)
            self.assertEqual(st["goal"], "target_50")
            self.assertEqual(st["durationMinutes"], 60)
            self.assertEqual(st["targetWinRate"], 50.0)
            self.assertEqual(st["resourceMode"], "low")

            # Modify budget dynamically
            upd = lab.update_budget(key, dict(cycles=4, durationMinutes=120, resourceMode="unattended"))
            self.assertEqual(upd["cycles"], 4)
            self.assertEqual(upd["durationMinutes"], 120)
            self.assertEqual(upd["resourceMode"], "unattended")

            # Register two models and verify rollback
            m1 = lab._register_model(job_id=key, parent_id=None, win_rate=28.0, wilson_ci=[20.0, 38.0],
                                     pairs=64, checkpoint={"memory": {"a": [4, 1.0]}, "champion": {"a": [4, 1.0]}})
            m2 = lab._register_model(job_id=key, parent_id=m1, win_rate=31.0, wilson_ci=[22.0, 41.0],
                                     pairs=64, checkpoint={"memory": {"b": [5, 1.5]}, "champion": {"b": [5, 1.5]}})
            self.assertEqual(lab.active_model()["id"], m2)
            lab.jobs[key]["state"] = "stopped"
            lab.active = None
            lab.save(lab.jobs[key])
            rb = lab.rollback_model(m1)
            self.assertEqual(rb["id"], m1)
            self.assertEqual(lab.active_model()["id"], m1)
            md = lab.report(key, fmt="markdown")
            self.assertIn("weiAI 训练报告", md)
            rec = offline_recommendations(latest_model=rb, failure_summary={}, quality_history=[])
            self.assertEqual(rec["source"], "offline")
            lab.db.close()

    def test_extended_agent_api_and_openapi(self):
        server = LocalServer(("127.0.0.1", 0), Handler)
        server.host = f"127.0.0.1:{server.server_port}"
        server.agent_token = "temporary-test-token"
        lab = server.lab = Mock()
        key = "a" * 12
        lab.jobs = {key: {}}
        lab.system_status.return_value = {"cpu_percent": 25.0}
        lab.list_models.return_value = [{"id": "m7-1", "winRate": 32.0}]
        lab.active_model.return_value = {"id": "m7-1", "winRate": 32.0}
        lab.best_model.return_value = {"id": "m7-1", "winRate": 32.0}
        lab.rollback_model.return_value = {"id": "m7-1", "active": True}
        lab.report.return_value = {"jobId": key}
        lab.failures_view.return_value = {"jobId": key, "summary": {}}
        lab.comparison_view.return_value = {"jobId": key, "cycles": []}
        lab.update_budget.return_value = {"id": key, "cycles": 5}
        lab.submit_candidate.return_value = {"id": "cand-1", "name": "probe"}
        lab.status.return_value = {"id": key, "state": "running"}

        t = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02})
        t.start()
        self.addCleanup(server.server_close)
        self.addCleanup(t.join)
        self.addCleanup(server.shutdown)

        base = f"http://{server.host}/api/v1"
        headers = {"Authorization": "Bearer temporary-test-token", "Content-Type": "application/json"}

        with urlopen(Request(base + "/openapi.json"), timeout=3) as r:
            spec = json.load(r)
            self.assertEqual(spec["openapi"], "3.1.0")
            self.assertIn("/api/v1/system", spec["paths"])

        for path in ("/system", "/models", "/models/best", f"/jobs/{key}/report", f"/jobs/{key}/failures", f"/jobs/{key}/comparison"):
            with urlopen(Request(base + path, headers=headers), timeout=3) as r:
                self.assertEqual(r.status, 200)

        req_patch = Request(base + f"/jobs/{key}/budget", data=json.dumps({"cycles": 5}).encode(), headers=headers, method="PATCH")
        with urlopen(req_patch, timeout=3) as r:
            self.assertEqual(json.load(r)["cycles"], 5)

        req_cand = Request(base + "/candidates", data=json.dumps({"name": "test", "params": {"level": 1.2}}).encode(), headers=headers, method="POST")
        with urlopen(req_cand, timeout=3) as r:
            self.assertEqual(json.load(r)["id"], "cand-1")


if __name__ == "__main__":
    unittest.main()
