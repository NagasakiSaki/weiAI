"""Local evolutionary and autonomous M7 training lab with dynamic resource scheduling and model registry."""
from __future__ import annotations

import csv
import io
import json
import random
import secrets
import sqlite3
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from dataclasses import asdict, replace
from multiprocessing.util import Finalize
from pathlib import Path
from typing import Any

from scripts.research import evaluate_one
from simulator import ProtocolSimulator
from simulator.runtime import GAME_VERSION, SOLO_DIFFICULTY, solo_mode
from .engine import identity, bind_database
from . import autotrain as auto
from .advisor import offline_recommendations
from .analyzer import FAILURE_TYPES, summarize_failures
from .curriculum import experiment, learn, plan, validate_plan
from .future import research_binary
from .horizon import STYLES, Style
from .pool import worker_limit
from .resources import DynamicWorkerPool, ResourceScheduler, SystemMonitor, recommend_workers
from .solo import Arena, paths
from .strategy_v2 import StrategyGenome

_REAL_PROCESS_POOL = ProcessPoolExecutor

LIMITS = dict(generations=20, population=12, train=512, select=1024, test=4096,
              workers=6, seed=2147483647)
BASES = ("capital", "boost", "carry", "flex", "repeat", "workshop")
ROOT = Path(__file__).resolve().parents[1]


def validate(c):
    if not isinstance(c, dict) or set(c) != set(LIMITS) | {"base", "control"}:
        raise ValueError("训练配置不完整")
    for key, limit in LIMITS.items():
        if type(c[key]) is not int or not (2 if key == "population" else 1) <= c[key] <= limit:
            raise ValueError(f"{key} 超出允许范围")
    if c["control"] not in ("pivot", "capital") or not isinstance(c["base"], str):
        raise ValueError("策略无效")
    return c["generations"] * c["population"] * c["train"] + 2 * (c["select"] + c["test"])


def mutate(parent, rng):
    def jitter(v):
        return round(min(2.6, max(.25, v * rng.uniform(.65, 1.45))), 3)
    return replace(parent, level=jitter(parent.level), hunt=jitter(parent.hunt),
                   gear=jitter(parent.gear), bridge=jitter(parent.bridge),
                   depth=rng.randint(2, 5), cash=rng.randint(2, 7),
                   shape=parent.shape ^ (rng.random() < .25),
                   invest=parent.invest ^ (rng.random() < .15))


def ranking(rows):
    scores = {}
    for r in sorted(rows, key=lambda x: x["seed"]):
        x = scores.setdefault(r["policy"], dict(name=r["policy"], games=0, wins=0,
                                               bosses=0, damage=0., rounds=0, curve=[]))
        x["games"] += 1
        x["wins"] += r["win"]
        x["bosses"] += bool(r["boss"])
        x["damage"] += r["fraction"]
        x["rounds"] += r["passed"]
        x["curve"].append(round(100 * x["wins"] / x["games"], 2))
    for x in scores.values():
        x["rate"] = x["curve"][-1]
        x["all_damage"] = x["damage"] / x["games"]
        x["damage"] = x["damage"] / max(x["bosses"], 1)
        x["rounds"] /= x["games"]
        stride = max(1, len(x["curve"]) // 150)
        x["curve"] = x["curve"][::-stride][::-1]
    return sorted(scores.values(), key=lambda x: (-x["wins"] / x["games"],
                  -x["all_damage"], -x["rounds"], x["name"]))


def stages(c, parent, results):
    # Replaying this generator reconstructs exactly the same candidates after a restart.
    rng = random.Random(c["seed"])
    n = c["generations"] * c["train"]
    seeds = rng.sample(range(1000000, 501000000), n)
    selection = rng.sample(range(501000000, 1001000000), c["select"])
    test = rng.sample(range(1001000000, 1501000000), c["test"])
    for g in range(c["generations"]):
        label = f"第 {g+1} 代"
        group = {f"G{g+1:02}-{i+1:02}": mutate(parent, rng) if i else parent
                 for i in range(c["population"])}
        yield label, group, seeds[g * c["train"]:(g + 1) * c["train"]]
        top = ranking(results[label])[:2]
        parent = group[top[0]["name"]]
    finalists = {x["name"]: group[x["name"]] for x in top}
    yield "复选", finalists, selection
    best = ranking(results["复选"])[0]["name"]
    yield "验收", {best: finalists[best], c["control"]: STYLES.get(c["control"])}, test


def init_worker(research=False, difficulty=SOLO_DIFFICULTY):
    global arena
    binary, data = paths()
    if research:
        binary = research_binary()
    sim = ProtocolSimulator(binary=binary, data=data)
    sim.start()
    Finalize(None, sim.shutdown, exitpriority=10)
    arena = Arena(sim, solo_mode(difficulty))


def play(seed, name, style):
    if isinstance(style, dict):
        return experiment(arena, seed, name, style)
    if style is not None:
        STYLES[name] = style
    return evaluate_one(arena, seed, name)


class Lab:
    def __init__(self, file, difficulty=SOLO_DIFFICULTY):
        self.difficulty = difficulty
        file = Path(file)
        file.parent.mkdir(parents=True, exist_ok=True)
        self.db_path = file
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.active = None
        self.monitor = SystemMonitor(file.parent)
        self.scheduler: ResourceScheduler | None = None
        self.active_pool: DynamicWorkerPool | None = None
        binary, data = paths()
        self.engine = identity(binary, research_binary(), data, self.difficulty)
        self.db = sqlite3.connect(file, check_same_thread=False)
        try:
            bind_database(self.db, self.engine)
        except Exception:
            self.db.close()
            raise
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.DatabaseError:
            pass
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY, meta TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS games(job TEXT, stage TEXT, seed INTEGER, policy TEXT, data TEXT,
                PRIMARY KEY(job,stage,seed,policy));
            CREATE TABLE IF NOT EXISTS models(
                id TEXT PRIMARY KEY,
                created INTEGER NOT NULL,
                parent_id TEXT,
                job_id TEXT,
                version TEXT NOT NULL,
                digest TEXT NOT NULL,
                win_rate REAL NOT NULL,
                wilson_low REAL NOT NULL,
                wilson_high REAL NOT NULL,
                pairs INTEGER NOT NULL,
                active INTEGER NOT NULL DEFAULT 0,
                meta TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS failures(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                seed INTEGER NOT NULL,
                stage TEXT,
                boss TEXT,
                failure_type TEXT NOT NULL,
                target_round INTEGER NOT NULL,
                severity REAL NOT NULL,
                resolved INTEGER NOT NULL DEFAULT 0,
                created INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS candidates(
                id TEXT PRIMARY KEY,
                created INTEGER NOT NULL,
                name TEXT NOT NULL,
                meta TEXT NOT NULL
            );
        """)
        self.jobs = {k: json.loads(v) for k, v in self.db.execute("SELECT * FROM jobs ORDER BY rowid DESC")}
        for job in self.jobs.values():
            if job["state"] in ("running", "pausing", "stopping"):
                job["state"] = "paused"
                self.save(job)

    def save(self, j):
        with self.db:
            self.db.execute(
                "INSERT INTO jobs VALUES (?,?) ON CONFLICT(id) DO UPDATE SET meta=excluded.meta",
                (j["id"], json.dumps(j)),
            )

    def rows(self, key):
        data = {}
        for stage, r in self.db.execute("SELECT stage,data FROM games WHERE job=? ORDER BY rowid", (key,)):
            data.setdefault(stage, []).append(json.loads(r))
        return data

    def system_status(self) -> dict[str, Any]:
        snap = self.monitor.snapshot()
        active_w = self.active_pool.active_workers if self.active_pool else 0
        if self.scheduler:
            res = self.scheduler.status(active_w)
        else:
            rec_w, reason = recommend_workers("balanced", snap, active_workers=active_w)
            res = {
                "mode": "balanced",
                "modeLabel": "均衡",
                "activeWorkers": active_w,
                "targetWorkers": rec_w,
                "maxWorkers": 6,
                "reserveRamMib": 3072,
                "throttleReason": reason,
                **snap.to_dict(),
            }
        db_bytes = self.db_path.stat().st_size if self.db_path.exists() else 0
        res["engine"] = self.engine
        res["dbSizeMib"] = round(db_bytes / (1024 * 1024), 2)
        return res

    def _failure_bank_entries(self, limit: int = 400) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT seed, stage, boss, failure_type, target_round, severity FROM failures "
            "WHERE resolved=0 ORDER BY id DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [
            {
                "seed": r[0],
                "stage": r[1] or "",
                "boss": r[2] or "",
                "failure_type": r[3],
                "target_round": r[4],
                "severity": r[5],
            }
            for r in rows
        ]

    def _record_failures(self, job_id: str, rows: list[dict[str, Any]]) -> None:
        now = int(time.time())
        inserts = []
        for r in rows:
            if r.get("original") or r.get("win"):
                continue
            f = r.get("failure") or {}
            ftype = f.get("primary")
            if not ftype:
                continue
            inserts.append((
                job_id,
                int(r["seed"]),
                str(r.get("stage") or ""),
                str(r.get("boss") or ""),
                str(ftype),
                int(f.get("targetRound") or 8),
                float(f.get("severity") or 0.5),
                now,
            ))
        if inserts:
            with self.db:
                self.db.executemany(
                    "INSERT INTO failures(job_id, seed, stage, boss, failure_type, target_round, severity, created) "
                    "VALUES (?,?,?,?,?,?,?,?)",
                    inserts,
                )

    def _register_model(
        self,
        *,
        job_id: str,
        parent_id: str | None,
        win_rate: float,
        wilson_ci: tuple[float, float] | list[float],
        pairs: int,
        checkpoint: dict[str, Any],
        note: str = "",
    ) -> str:
        vid = "m7-" + secrets.token_hex(4)
        meta = {
            "id": vid,
            "created": int(time.time()),
            "parentId": parent_id,
            "jobId": job_id,
            "version": GAME_VERSION,
            "difficulty": self.difficulty, "digest": self.engine["digest"],
            "bestRate": round(win_rate, 2),
            "wilsonCI": [round(float(wilson_ci[0]), 2), round(float(wilson_ci[1]), 2)],
            "pairs": int(pairs),
            "note": note,
            "checkpoint": {
                "memory": checkpoint.get("memory", {}),
                "champion": checkpoint.get("champion", {}),
                "genome": checkpoint.get("genome"),
                "value_model": checkpoint.get("value_model"),
                "historical_best_rate": checkpoint.get("historical_best_rate", round(win_rate, 2)),
            },
        }
        with self.db:
            self.db.execute("UPDATE models SET active=0 WHERE version=? AND digest=?", (GAME_VERSION, self.engine["digest"]))
            self.db.execute(
                "INSERT INTO models(id, created, parent_id, job_id, version, digest, win_rate, wilson_low, wilson_high, pairs, active, meta) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,1,?)",
                (
                    vid,
                    meta["created"],
                    parent_id,
                    job_id,
                    GAME_VERSION,
                    self.engine["digest"],
                    float(win_rate),
                    float(wilson_ci[0]),
                    float(wilson_ci[1]),
                    int(pairs),
                    json.dumps(meta),
                ),
            )
        return vid

    def list_models(self) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT id, created, parent_id, job_id, version, digest, win_rate, wilson_low, wilson_high, pairs, active, meta "
            "FROM models ORDER BY created DESC, rowid DESC"
        ).fetchall()
        out = []
        for r in rows:
            meta = json.loads(r[11])
            out.append({
                "id": r[0],
                "created": r[1],
                "parentId": r[2],
                "jobId": r[3],
                "version": r[4],
                "digest": r[5],
                "winRate": r[6],
                "wilsonCI": [r[7], r[8]],
                "pairs": r[9],
                "active": bool(r[10]),
                "note": meta.get("note", ""),
                "memorySize": len((meta.get("checkpoint") or {}).get("memory", {})),
                "championSize": len((meta.get("checkpoint") or {}).get("champion", {})),
            })
        return out

    def best_model(self) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT meta, active FROM models WHERE version=? AND digest=? ORDER BY win_rate DESC, wilson_low DESC, created DESC LIMIT 1",
            (GAME_VERSION, self.engine["digest"]),
        ).fetchone()
        if not row:
            return None
        meta = json.loads(row[0])
        meta["active"] = bool(row[1])
        return meta

    def active_model(self) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT meta FROM models WHERE version=? AND digest=? AND active=1 ORDER BY rowid DESC LIMIT 1",
            (GAME_VERSION, self.engine["digest"]),
        ).fetchone()
        if not row:
            return None
        meta = json.loads(row[0])
        meta["active"] = True
        return meta

    def rollback_model(self, version_id: str) -> dict[str, Any]:
        with self.lock:
            if self.active:
                raise ValueError("任务运行中无法回滚，请先暂停或停止训练")
            row = self.db.execute("SELECT meta, version, digest FROM models WHERE id=?", (version_id,)).fetchone()
            if not row:
                raise ValueError("未找到指定模型版本")
            meta = json.loads(row[0])
            if row[1] != GAME_VERSION or row[2] != self.engine["digest"]:
                raise ValueError("模型版本与当前战斗数据不匹配")
            with self.db:
                self.db.execute("UPDATE models SET active=0 WHERE version=? AND digest=?", (GAME_VERSION, self.engine["digest"]))
                self.db.execute("UPDATE models SET active=1 WHERE id=?", (version_id,))
            meta["active"] = True
            return meta

    def action(self, action, key=None, config=None):
        with self.lock:
            j = self.jobs.get(key)
            if action in ("pause", "stop") and j and j["state"] == "running":
                j["state"] = "pausing" if action == "pause" else "stopping"
                self.stop.set()
                self.save(j)
                return key
            if self.active:
                raise ValueError("已有任务运行，请先暂停")
            if action in ("start","resume"):
                binary, data = paths()
                if identity(binary, research_binary(), data, self.difficulty) != self.engine:
                    raise ValueError("引擎或配置已变化，请重启并使用匹配的训练库")
            if action == "start":
                snap = self.monitor.snapshot()
                if snap.disk_free_mib < 512:
                    raise ValueError(f"磁盘剩余空间不足（{snap.disk_free_mib} MiB），请清理后重试")
                research = isinstance(config, dict) and "mode" in config
                if research and not research_binary().is_file():
                    raise ValueError("请先构建研究引擎 scripts.build_scenario")
                automatic = research and config["mode"] == "auto"
                if automatic:
                    used = {s for x in self.jobs.values() for block in x["config"].get("blocks", [])
                            for group in block for s in group}
                    rmode = config.get("resourceMode", "balanced")
                    rec_w, _ = recommend_workers(rmode if rmode in ("low", "balanced", "high", "unattended") else "balanced", snap)
                    config = auto.make_plan({k: v for k, v in config.items() if k != "mode"}, rec_w, used)
                    total = config["perCycle"] * config["cycles"]
                else:
                    total = validate_plan(config) if research else validate(config)
                base = "capital" if research else config["base"]
                if base in BASES:
                    parent = asdict(STYLES[base])
                elif base in self.jobs and self.jobs[base].get("winner"):
                    parent = self.jobs[base]["winner"]
                else:
                    raise ValueError("找不到起始策略")
                key = secrets.token_hex(6)
                j = dict(id=key, state="new", config=config, parent=parent, created=int(time.time()),
                         difficulty=self.difficulty, digest=self.engine["digest"], version=GAME_VERSION, total=total, done=0,
                         stage="准备", styles={}, elapsed=0)
                if automatic:
                    active_mod = self.active_model()
                    previous = self.latest_model()
                    if active_mod:
                        cp = active_mod["checkpoint"]
                        source_id = active_mod.get("jobId") or active_mod["id"]
                    elif previous:
                        cp = previous.get("checkpoint", {})
                        source_id = previous["id"]
                    else:
                        cp = {}
                        source_id = None
                    j.update(
                        source=source_id,
                        sourceModelId=active_mod["id"] if active_mod else None,
                        initial=dict(
                            memory=cp.get("memory", {}),
                            champion=cp.get("champion", {}),
                            genome=cp.get("genome"),
                            value_model=cp.get("value_model"),
                            historical_best_rate=cp.get("historical_best_rate", 0.0),
                        ),
                    )
                self.jobs = {key: j, **self.jobs}
            elif action != "resume" or not j or j["state"] not in ("paused", "failed", "stopped"):
                raise ValueError("操作与任务状态不符")
            if j["config"].get("mode") == "auto":
                if j["config"]["revision"] != auto.VERSION or j["version"] != GAME_VERSION:
                    raise ValueError("训练架构已更新，请新建任务")
                latest = self.latest_model()
                active_mod = self.active_model()
                if active_mod and j.get("sourceModelId") and j.get("sourceModelId") != active_mod["id"]:
                    raise ValueError("当前采用模型已切换，请从首页开始新一轮训练")
                if not j.get("sourceModelId") and j["source"] != (latest or {}).get("id"):
                    raise ValueError("已有更新的训练成果，请从首页继续新一轮")
            if j["digest"] != self.engine["digest"]:
                raise ValueError("战斗版本已变更，请新建任务")
            j.update(state="running", error="", since=time.time(), stopReason="")
            self.save(j)
            self.active = key
            self.stop.clear()
            self.thread = threading.Thread(target=self.run, args=(j,), daemon=True)
            self.thread.start()
            return key

    def update_budget(self, key: str, patch: dict[str, Any]) -> dict[str, Any]:
        """Modify training budget or resource mode dynamically for a running or paused job."""
        with self.lock:
            j = self.jobs.get(key)
            if not j or j["config"].get("mode") != "auto":
                raise ValueError("仅支持调整自动训练任务预算")
            c = j["config"]
            if "resourceMode" in patch and patch["resourceMode"] is not None:
                rm = patch["resourceMode"]
                if rm not in ("low", "balanced", "high", "unattended"):
                    raise ValueError("未知资源模式")
                c["resourceMode"] = rm
                if self.scheduler:
                    self.scheduler = ResourceScheduler(mode=rm, monitor=self.monitor, max_workers=c.get("workers"))
            if "durationMinutes" in patch:
                dm = patch["durationMinutes"]
                if dm is not None and (type(dm) is not int or not 1 <= dm <= 1440):
                    raise ValueError("训练时长应在 1–1440 分钟之间")
                c["durationMinutes"] = dm
            if "maxGames" in patch:
                mg = patch["maxGames"]
                if mg is not None and (type(mg) is not int or not 1 <= mg <= 50000):
                    raise ValueError("最大局数应在 1–50000 之间")
                c["maxGames"] = mg
            if "targetWinRate" in patch:
                tw = patch["targetWinRate"]
                if tw is not None and (isinstance(tw, bool) or not 1.0 <= float(tw) <= 100.0):
                    raise ValueError("目标通关率应在 1–100 之间")
                c["targetWinRate"] = float(tw) if tw is not None else None
            if "stopNoImprove" in patch and patch["stopNoImprove"] is not None:
                sn = patch["stopNoImprove"]
                if type(sn) is not int or not 0 <= sn <= 20:
                    raise ValueError("早停轮数应在 0–20 之间")
                c["stopNoImprove"] = sn
            if "cycles" in patch and patch["cycles"] is not None:
                nc = patch["cycles"]
                if type(nc) is not int or not len(j.get("checkpoint", {}).get("history", [])) < nc <= 100:
                    raise ValueError("新轮数必须大于已完成轮数且不超过 100")
                cur_blocks = c["blocks"]
                if nc > len(cur_blocks):
                    used = {s for x in self.jobs.values() for blk in x["config"].get("blocks", []) for grp in blk for s in grp}
                    rng = random.Random(c["seed"] + nc * 37)
                    t_n, s_n, v_n = auto.PRESETS[c["preset"]]
                    for _ in range(nc - len(cur_blocks)):
                        blk = []
                        for start, cnt in ((1501000000, t_n), (1531000000, s_n), (1561000000, v_n)):
                            batch = []
                            while len(batch) < cnt:
                                s = rng.randrange(start, start + 30000000)
                                if s not in used:
                                    used.add(s)
                                    batch.append(s)
                            blk.append(batch)
                        cur_blocks.append(blk)
                elif nc < len(cur_blocks):
                    del cur_blocks[nc:]
                c["cycles"] = nc
                j["total"] = c["perCycle"] * nc
            self.save(j)
            return self.status(key)

    def _check_budget_reached(self, j: dict[str, Any]) -> str | None:
        c = j["config"]
        if c.get("mode") != "auto":
            return None
        elapsed = j["elapsed"] + (time.time() - j["since"] if "since" in j else 0)
        dm = c.get("durationMinutes")
        if dm and elapsed >= dm * 60:
            return f"已达到设定训练时长（{dm} 分钟）"
        mg = c.get("maxGames")
        if mg and j["done"] >= mg:
            return f"已达到设定总局数上限（{mg} 局）"
        cp = j.get("checkpoint") or {}
        hist = cp.get("history") or []
        if hist:
            last = hist[-1]
            tw = c.get("targetWinRate")
            if tw and last.get("pairs", 0) >= 32 and max(last.get("oldRate", 0), last.get("newRate", 0)) >= tw:
                return f"已达成目标通关率（≥ {tw:.1f}%）"
            sn = c.get("stopNoImprove") or 0
            if sn > 0 and cp.get("consecutive_no_improve", 0) >= sn:
                return f"连续 {sn} 轮未显著提升，触发自动早停保护"
        return None

    def run(self, j):
        c, key = j["config"], j["id"]
        try:
            with self.lock:
                results = self.rows(key)
                bank = self._failure_bank_entries() if c.get("mode") == "auto" else None
            research = "mode" in c
            if c.get("mode") == "auto":
                batches = auto.batches(j, results, failure_bank=bank)
            else:
                batches = plan(c, results) if research else stages(c, Style(**j["parent"]), results)

            use_dynamic = (ProcessPoolExecutor is _REAL_PROCESS_POOL) and c.get("mode") == "auto"
            setup_args = (research, self.difficulty)
            budget_stop = None
            completed_all_batches = False

            if use_dynamic:
                rmode = c.get("resourceMode", "balanced")
                self.scheduler = ResourceScheduler(mode=rmode, monitor=self.monitor, max_workers=c.get("workers"))
                pool = DynamicWorkerPool(self.scheduler, init_worker, setup_args, poll_interval=1.5)
                self.active_pool = pool
                try:
                    for label, group, seeds in batches:
                        budget_stop = self._check_budget_reached(j)
                        if budget_stop:
                            break
                        if self.monitor.snapshot().disk_free_mib < 512:
                            j["error"] = "磁盘可用空间低于 512 MiB，已安全暂停"
                            self.stop.set()
                            break
                        rows = results.setdefault(label, [])
                        if len(rows) == len(group) * len(seeds):
                            continue
                        with self.lock:
                            j.update(stage=label, styles={})
                            self.save(j)
                        seen = {(r["seed"], r["policy"]) for r in rows}
                        tasks = iter((s, k, v) for s in seeds for k, v in group.items() if (s, k) not in seen)

                        def on_res(row):
                            with self.lock, self.db:
                                self.db.execute(
                                    "INSERT INTO games VALUES (?,?,?,?,?)",
                                    (key, label, row["seed"], row["policy"], json.dumps(row)),
                                )
                                rows.append(row)
                                j["done"] += 1
                                self.save(j)
                            if self._check_budget_reached(j):
                                self.stop.set()

                        pool.run_batch(tasks, play, self.stop, on_res)
                        if self.stop.is_set():
                            budget_stop = self._check_budget_reached(j)
                            if j["done"] < j["total"]:
                                break
                        if len({(r["seed"], r["stage"]) for r in rows}) != len(seeds):
                            raise ValueError("同种子地图不匹配")
                        if label.endswith("回溯学习"):
                            self._record_failures(key, rows)
                        elif label.endswith("独立验证"):
                            cp = j.get("checkpoint") or {}
                            hist = cp.get("history") or []
                            if hist:
                                last_h = hist[-1]
                                q = last_h.get("quality") or {}
                                if last_h.get("promoted") or (self.active_model() is None and last_h.get("pairs", 0) >= 32):
                                    self._register_model(
                                        job_id=key,
                                        parent_id=j.get("sourceModelId"),
                                        win_rate=q.get("currentBestRate", 0.0),
                                        wilson_ci=q.get("wilsonCI", [0.0, 0.0]),
                                        pairs=last_h.get("pairs", 0),
                                        checkpoint=cp,
                                        note=f"第 {last_h.get('cycle')} 轮验证（{'已晋级' if last_h.get('promoted') else '基线建档'}）",
                                    )
                    else:
                        completed_all_batches = True
                finally:
                    pool.close()
                    self.active_pool = None
            else:
                setup = dict(initargs=setup_args) if research or self.difficulty != SOLO_DIFFICULTY else {}
                with ProcessPoolExecutor(min(c["workers"], j["total"]), initializer=init_worker, **setup) as pool:
                    for label, group, seeds in batches:
                        budget_stop = self._check_budget_reached(j)
                        if budget_stop:
                            break
                        rows = results.setdefault(label, [])
                        if len(rows) == len(group) * len(seeds):
                            continue
                        with self.lock:
                            j.update(stage=label, styles={} if research else {k: asdict(v) if v else None for k, v in group.items()})
                            self.save(j)
                        seen = {(r["seed"], r["policy"]) for r in rows}
                        tasks = iter((s, k, v) for s in seeds for k, v in group.items() if (s, k) not in seen)
                        pending = set()
                        while True:
                            while len(pending) < c["workers"] and not self.stop.is_set():
                                task = next(tasks, None)
                                if task is None:
                                    break
                                pending.add(pool.submit(play, *task))
                            if not pending:
                                break
                            ready, pending = wait(pending, return_when=FIRST_COMPLETED)
                            for future in ready:
                                row = future.result()
                                with self.lock, self.db:
                                    self.db.execute(
                                        "INSERT INTO games VALUES (?,?,?,?,?)",
                                        (key, label, row["seed"], row["policy"], json.dumps(row)),
                                    )
                                    rows.append(row)
                                    j["done"] += 1
                                    self.save(j)
                        if self.stop.is_set() and j["done"] < j["total"]:
                            break
                        if len({(r["seed"], r["stage"]) for r in rows}) != len(seeds):
                            raise ValueError("同种子地图不匹配")

            with self.lock:
                if budget_stop:
                    j.update(state="done", stopReason=budget_stop)
                elif (completed_all_batches or j["done"] >= j["total"]) and c.get("mode") == "auto":
                    j["total"] = max(j["total"], j["done"])
                    j.update(state="done", stopReason="已完成全部预定训练轮次")
                elif j["done"] == j["total"] and research:
                    j.update(state="done", table=learn(results.get("回溯学习", [])))
                elif j["done"] == j["total"]:
                    best = ranking(results["复选"])[0]["name"]
                    j.update(state="done", winner=j["styles"][best], best=best,
                             identical=j["styles"][best] == j["styles"][c["control"]])
                elif j["state"] == "stopping":
                    j.update(state="stopped", stopReason="用户安全停止并保留已保存成果")
                else:
                    j["state"] = "paused"
                if c.get("mode") == "auto" and j["state"] in ("done", "stopped"):
                    cp = j.get("checkpoint") or {}
                    hist = cp.get("history") or []
                    if hist and self.active_model() is None and hist[-1].get("pairs", 0) >= 32:
                        last_h = hist[-1]
                        q = last_h.get("quality") or {}
                        self._register_model(
                            job_id=key,
                            parent_id=j.get("sourceModelId"),
                            win_rate=q.get("currentBestRate", 0.0),
                            wilson_ci=q.get("wilsonCI", [0.0, 0.0]),
                            pairs=last_h.get("pairs", 0),
                            checkpoint=cp,
                            note=f"第 {last_h.get('cycle')} 轮验证（{'已晋级' if last_h.get('promoted') else '基线建档'}）",
                        )
                    self._save_report_files(j)
        except Exception as e:
            with self.lock:
                j.update(state="failed", error=str(e)[:500])
        finally:
            with self.lock:
                if "since" in j:
                    j["elapsed"] += time.time() - j.pop("since")
                self.active = None
                self.scheduler = None
                self.save(j)

    def _save_report_files(self, j: dict[str, Any]) -> None:
        try:
            rep_dir = self.db_path.parent / "reports"
            rep_dir.mkdir(parents=True, exist_ok=True)
            rep_json = self.report(j["id"], fmt="json")
            rep_md = self.report(j["id"], fmt="markdown")
            (rep_dir / f"{j['id']}.json").write_text(json.dumps(rep_json, ensure_ascii=False, indent=2), encoding="utf-8")
            (rep_dir / f"{j['id']}.md").write_text(rep_md, encoding="utf-8")
        except OSError:
            pass

    def latest_model(self):
        return next((x for x in self.jobs.values() if x["config"].get("mode") == "auto"
                     and x["state"] == "done" and x["config"]["revision"] == auto.VERSION
                     and x["digest"] == self.engine["digest"] and x["version"] == GAME_VERSION), None)

    def status(self, key=None, model=False):
        with self.lock:
            latest = self.latest_model()
            active_mod = self.active_model()
            if not key:
                key = self.active or next((k for k, x in self.jobs.items()
                                           if x["config"].get("mode") == "auto"), None)
            j = self.jobs.get(key)
            if not j:
                out = dict(id=None, difficulty=self.difficulty, state="idle", active=None, resources=self.system_status())
                if active_mod:
                    out["activeModel"] = {k: active_mod[k] for k in ("id", "bestRate", "wilsonCI", "pairs", "created")}
                return out
            c = j["config"]
            cp = j.get("checkpoint", j.get("initial", {}))
            elapsed = j["elapsed"] + (time.time() - j["since"] if self.active == key and "since" in j else 0)
            done_cnt = int(j.get("done") or 0)
            total_cnt = int(j.get("total") or 0)
            gph = round(done_cnt / max(elapsed / 3600.0, 1e-4), 1) if done_cnt > 0 and elapsed > 1.0 else 0.0
            eta_sec = None
            if self.active == key and done_cnt > 0 and total_cnt > done_cnt and gph > 0:
                rem_games = total_cnt - done_cnt
                eta_games = int(rem_games / gph * 3600.0)
                dm = c.get("durationMinutes")
                if dm:
                    eta_time = max(0, int(dm * 60 - elapsed))
                    eta_sec = min(eta_games, eta_time)
                else:
                    eta_sec = eta_games
            elif self.active == key and c.get("durationMinutes"):
                eta_sec = max(0, int(c["durationMinutes"] * 60 - elapsed))

            hist = cp.get("history", [])
            last_h = hist[-1] if hist else None
            last_q = (last_h or {}).get("quality")
            best_rate = (
                (active_mod or {}).get("bestRate")
                or (last_q or {}).get("currentBestRate")
                or cp.get("historical_best_rate", 0.0)
            )
            hist_best = max(
                float(cp.get("historical_best_rate") or 0.0),
                float((self.best_model() or {}).get("bestRate") or 0.0),
                float((last_q or {}).get("historicalBestRate") or 0.0),
            )
            out = {k: j.get(k) for k in ("id", "state", "source", "stage", "done", "total", "version", "digest", "error", "stopReason")}
            out.update(
                mode=c.get("mode", "evolution"), difficulty=self.difficulty,
                active=self.active,
                preset=c.get("preset"),
                goal=c.get("goal", "winrate"),
                goalLabel=auto.GOALS.get(c.get("goal", "winrate"), "提升通关率"),
                resourceMode=c.get("resourceMode", "balanced"),
                durationMinutes=c.get("durationMinutes"),
                maxGames=c.get("maxGames"),
                targetWinRate=c.get("targetWinRate"),
                stopNoImprove=c.get("stopNoImprove"),
                cycles=c.get("cycles"),
                workers=c["workers"],
                revision=c.get("revision"),
                history=hist,
                memorySize=len(cp.get("memory", {})),
                championSize=len(cp.get("champion", {})),
                hasGenome=cp.get("genome") is not None,
                current=(latest or {}).get("id"),
                activeModelId=(active_mod or {}).get("id"),
                bestRate=round(float(best_rate), 2),
                historicalBestRate=round(float(hist_best), 2),
                quality=last_q,
                failures=cp.get("failure_summary") or {},
                curriculum=j.get("curriculum") or {},
                gamesPerHour=gph,
                etaSeconds=eta_sec,
                resources=self.system_status(),
                elapsed=int(elapsed),
            )
            if model:
                if c.get("mode") != "auto" or j["state"] not in ("done", "stopped"):
                    raise ValueError("需要已完成的自动训练任务")
                out.update(
                    base="M7 AdaptiveFuture" if cp.get("genome") is not None else "M6.5 Future",
                    champion=cp.get("champion", {}),
                    genome=cp.get("genome"),
                    valueModel=cp.get("value_model"),
                    width=c["width"],
                    samples=c["samples"],
                )
            return out

    def failures_view(self, key=None) -> dict[str, Any]:
        with self.lock:
            st = self.status(key)
            summary = dict(st.get("failures") or {})
            if not summary.get("breakdown") and st.get("id"):
                rows = [r for grp in self.rows(st["id"]).values() for r in grp if not r.get("win") and not r.get("original")]
                if rows:
                    summary = summarize_failures(rows)
            return {
                "jobId": st.get("id"),
                "taxonomy": FAILURE_TYPES,
                "summary": summary,
                "bankCount": self.db.execute("SELECT COUNT(*) FROM failures WHERE resolved=0").fetchone()[0],
            }

    def comparison_view(self, key=None) -> dict[str, Any]:
        with self.lock:
            st = self.status(key)
            hist = st.get("history") or []
            return {
                "jobId": st.get("id"),
                "cycles": [
                    {
                        "cycle": h.get("cycle"),
                        "variant": h.get("variant"),
                        "pairs": h.get("pairs"),
                        "old": h.get("old"),
                        "new": h.get("new"),
                        "rescued": h.get("rescued"),
                        "regressed": h.get("regressed"),
                        "p": h.get("p"),
                        "screened": h.get("screened"),
                        "promoted": h.get("promoted"),
                        "quality": h.get("quality"),
                    }
                    for h in hist
                ],
                "latestQuality": st.get("quality"),
            }

    def recommendations(self) -> dict[str, Any]:
        with self.lock:
            st = self.status()
            active_mod = self.active_model() or self.best_model()
            return offline_recommendations(
                latest_model=active_mod,
                failure_summary=st.get("failures"),
                quality_history=[h["quality"] for h in (st.get("history") or []) if h.get("quality")],
            )

    def submit_candidate(self, data: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(data, dict) or not isinstance(data.get("name"), str) or not isinstance(data.get("params"), dict):
            raise ValueError("候选策略需提供 name 和 params 对象")
        cid = "cand-" + secrets.token_hex(4)
        genome = StrategyGenome.from_dict(data["params"]).to_dict()
        rec = {
            "id": cid,
            "created": int(time.time()),
            "name": data["name"][:64],
            "genome": genome,
            "table": data.get("table") or {},
        }
        with self.lock, self.db:
            self.db.execute("INSERT INTO candidates VALUES (?,?,?,?)", (cid, rec["created"], rec["name"], json.dumps(rec)))
        return rec

    def report(self, key=None, fmt: str = "json") -> dict[str, Any] | str:
        with self.lock:
            st = self.status(key)
            rec = self.recommendations()
            payload = {
                "jobId": st.get("id"),
                "state": st.get("state"),
                "goal": st.get("goalLabel"),
                "version": st.get("version"),
                "difficulty": self.difficulty,
                "engine": self.engine,
                "done": st.get("done"),
                "total": st.get("total"),
                "elapsedSeconds": st.get("elapsed"),
                "bestRate": st.get("bestRate"),
                "historicalBestRate": st.get("historicalBestRate"),
                "stopReason": st.get("stopReason"),
                "quality": st.get("quality"),
                "failures": st.get("failures"),
                "curriculum": st.get("curriculum"),
                "history": st.get("history") or [],
                "recommendation": rec,
                "model": self.active_model() or self.best_model(),
            }
            if fmt != "markdown":
                return payload
            lines = [
                f"# weiAI 训练报告 · {payload['jobId'] or '未命名'}",
                "",
                f"- **状态**: {payload['state']} ({payload['stopReason'] or '进行中'})",
                f"- 独立规程 {self.engine['difficulty']} · 引擎 `{self.engine['release']}` · {self.engine['profile']} · `{self.engine['digest']}`",
                f"- 未加载可选表 {', '.join(self.engine['missing']) or '无'}",
                f"- **目标**: {payload['goal']} · **版本**: `{payload['version']}`",
                f"- **进度**: {payload['done']} / {payload['total']} 局 · **耗时**: {payload['elapsedSeconds']} 秒",
                f"- **当前最佳通关率**: {payload['bestRate']}% · **历史最佳**: {payload['historicalBestRate']}%",
                "",
                "## 逐轮独立验证趋势",
            ]
            for h in payload["history"]:
                q = h.get("quality") or {}
                diag = (q.get("diagnosis") or {}).get("label", "—")
                ci = q.get("wilsonCI") or [0, 0]
                lines.append(
                    f"- 第 {h['cycle']} 轮 (`{h['variant']}`): 原 {h['old']}/{h['pairs']} vs 新 {h['new']}/{h['pairs']} "
                    f"(95% CI {ci[0]}%–{ci[1]}%, 挽回 {h['rescued']}, 退步 {h['regressed']}, p={h['p']:.4f}) "
                    f"· 行为变化 {q.get('behaviorChangeRate', 0)}% · {diag} · {'已晋级' if h['promoted'] else '未晋级'}"
                )
            lines.append("")
            lines.append("## 主要失败原因")
            for b in (payload["failures"] or {}).get("breakdown") or []:
                lines.append(f"- {b['label']}: 占比 {b['share']}%（平均定位第 {b['avgTargetRound']} 轮）")
            lines.append("")
            lines.append("## AI 总结与下一步建议")
            lines.append(f"- {rec['summary']}")
            for hyp in rec.get("hypotheses") or []:
                lines.append(f"- 研究假设：{hyp}")
            return "\n".join(lines)

    def view(self, key, stage):
        with self.lock:
            if not key:
                key = self.active or next(iter(self.jobs), "")
            j = self.jobs.get(key)
            history = [{k: v for k, v in x.items() if k in ("id", "created", "state", "done", "total", "stage", "best")}
                       for x in self.jobs.values()]
            out = dict(active=self.active, history=history, difficulty=self.difficulty)
            if j:
                label = stage or j["stage"]
                labels = [r[0] for r in self.db.execute(
                    "SELECT stage FROM games WHERE job=? GROUP BY stage ORDER BY min(rowid)", (key,))]
                if j["stage"] not in labels:
                    labels.append(j["stage"])
                if label not in labels:
                    label = j["stage"]
                rows = [json.loads(r[0]) for r in self.db.execute(
                    "SELECT data FROM games WHERE job=? AND stage=? ORDER BY seed,policy", (key, label))]
                reviews = label.endswith("回溯学习") or label == "单局回溯"
                out.update(job=dict(j), labels=labels, label=label, scores=[] if reviews else ranking(rows))
                if "mode" in j["config"]:
                    out["cases"] = [r["seed"] for r in rows if r["policy"] in ("candidate", "review", "future")]
                    if reviews:
                        out["verified"] = sum(r["verified"] for r in rows)
                        out["changed"] = sum(bool((r["lesson"] or {}).get("winner")) for r in rows)
            return out

    def detail(self, key, label, seed):
        with self.lock:
            row = self.db.execute("SELECT data FROM games WHERE job=? AND stage=? AND seed=? AND policy IN ('review','future','candidate')",
                                  (key, label, seed)).fetchone()
        if not row:
            return {}
        obj = json.loads(row[0])
        if "search" in obj:
            obj["search"] = json.loads(obj["search"])
        return obj

    def export(self, key):
        with self.lock:
            groups = self.rows(key)
        buf = io.StringIO()
        fields = list(dict.fromkeys(k for rows in groups.values() for r in rows for k in r))
        writer = csv.DictWriter(buf, ["phase", *fields])
        writer.writeheader()
        for label, rows in groups.items():
            for r in rows:
                writer.writerow(dict(phase=label, **{k: json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v
                                                      for k, v in r.items()}))
        return buf.getvalue().encode("utf-8-sig")
